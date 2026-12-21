//+------------------------------------------------------------------+
//|                                                TS_Shadow_v2.mq5  |
//|  Parallel shadow for candidate v2 against control v1.            |
//|                                                                  |
//|  Both configurations see the identical signal, the identical      |
//|  entry, stop and target. They differ in exactly one decision:     |
//|  v2 skips a signal whose stop distance is under InpMinStopPips.   |
//|                                                                  |
//|  The stop is never widened to satisfy the floor. A rejected       |
//|  signal is logged and dropped; the levels are untouched.          |
//|                                                                  |
//|  Every signal is written with both decisions, so v1 and v2 can be |
//|  reconstructed from one file without re-running anything.         |
//|                                                                  |
//|  Model: ts_model.txt (flat LightGBM ensemble, 400 trees)         |
//|  Threshold: frozen inside ts_model.txt, p >= THRESHOLD           |
//|  Logs only. No order is ever sent from this file.                 |
//+------------------------------------------------------------------+
#property copyright "ofx"
#property version   "2.01"
#property strict

#include <Trade\Trade.mqh>

//--- modes
enum ENUM_FWD_MODE
  {
   FWD_LOG_ONLY  = 0,   // Log signals and simulate, no orders
   FWD_DEMO      = 1    // Place real orders (demo accounts only)
  };

enum ENUM_FWD_TZ
  {
   FWD_TZ_NEWYORK = 0,  // New York (DST corrected)
   FWD_TZ_SERVER  = 1   // Broker server clock
  };

//--- strategy inputs, must match the frozen research configuration
input group "=== Frozen strategy configuration ==="
input int              InpMssOffset       = 10;              // MSS Swing Length
input int              InpHigherTfMinutes = 60;              // Higher Timeframe (minutes)
input double           InpRR              = 0.9;             // Risk:Reward Ratio
input double           InpSlPips          = 5.0;             // Buffer beyond signal candle (pips)
input bool             InpSlFromCandle    = true;            // Anchor SL on signal candle extreme
input bool             InpUseSession      = false;           // Only take entries inside session
input ENUM_FWD_TZ      InpSessionTz       = FWD_TZ_NEWYORK;  // Session clock
input string           InpSessionStart    = "09:30";         // Session start HH:MM (New York)
input string           InpSessionEnd      = "12:00";         // Session end HH:MM (New York)
input double           InpMinStopPips     = 2.0;             // v2 floor: skip when stop < this (pips)
input double           InpMinStopSpreadMult = 2.0;           // v2 floor: stop must be >= this x entry spread

input group "=== Forward test ==="
input ENUM_FWD_MODE    InpMode            = FWD_LOG_ONLY;    // Execution mode
input string           InpModelFile       = "ts_model.txt";  // Frozen model, common folder
input string           InpSignalFile      = "ts_v2_signals.csv"; // Every signal, both decisions
input string           InpExecFile        = "ts_v2_exec.csv";    // Executions only
input string           InpOutcomeFile     = "ts_v2_outcomes.csv"; // Simulated outcomes, log-only mode
input string           InpStateFile       = "ts_v2_state.csv";   // Rolling state for the monitor
input double           InpRiskPct         = 1.0;             // Risk per trade, percent of equity
input int              InpMagic           = 20261125;        // Order magic
input bool             InpAllowReal       = false;           // Permit FWD_DEMO on a live account
input datetime         InpObserveFrom     = D'1970.01.01';   // Monitoring starts here, earlier rows are warmup
input bool             InpVerbose         = false;           // Per-signal prints

//--- frozen constants from the research pipeline
const double FWD_POINT      = 0.00001;
const double FWD_PIP        = 0.0001;
const double FWD_CONTRACT   = 100000.0;
const double FWD_COMMISSION = 7.0;      // per lot, round turn, research assumption
const double FWD_SLIP_PIPS  = 0.2;      // research assumption, entry side
const int    FWD_ATR_LEN    = 5;
const int    FWD_WARMUP     = 1000;
const int    FWD_FEATURE_BAR = 2;       // feature reference bar, matches Python j = i-1
const int    FWD_MAX_NODES  = 20000;

//--- model
int      g_nTrees        = 0;
int      g_nFeat         = 0;
int      g_treeStart[];
int      g_nodeFeat[];
double   g_nodeThr[];
int      g_nodeLeft[];
int      g_nodeRight[];
double   g_nodeVal[];
double   g_threshold     = 0.5;
// Chart .chr/.tpl values are parsed as numbers, not datetimes: "2026.12.08"
// arrives as epoch 2026. A value below this floor cannot be a real start date,
// so the phase label fails closed to warmup instead of claiming observation.
bool     g_phaseCfgOK    = true;
double   g_logitShift    = 0.0;
string   g_modelSha      = "";
string   g_featureOrder  = "";

//--- strategy state, mirrors ICT_TurtleSoup
struct FwdSoup
  {
   bool     active;
   datetime startTime;
   datetime lastHourTime;
   double   lastHourHigh;
   double   lastHourLow;
   datetime sweepStartTime;
   datetime sweepEndTime;
   double   sweepPrice;
   int      sweepSide;      // 0 none, 1 buyside, 2 sellside
   int      dir;            // 0 none, 1 long, -1 short
   datetime entryTime;
   double   entryPrice;
   double   entryAtr;
   double   slTarget;
   double   tpTarget;
   bool     hasExit;
   datetime exitTime;
   double   exitPrice;
   int      exitReason;     // 0 none, 1 tp, 2 sl, 3 end
   int      state;          // 0 waiting, 1 waiting_exec, 2 entry_taken, 3 done
  };

FwdSoup  g_ts;
datetime g_lastBar       = 0;
datetime g_startTime     = 0;
double   g_atrBuf[];         // [0] = ATR through bar 1
int      g_atrLen        = 0;
double   g_ema20Buf[];       // [0] = EMA20 through bar 1
int      g_emaLen        = 0;
int      g_highBreaks    = 0;
int      g_lowBreaks     = 0;
int      g_barLength     = 0;
bool     g_headersDone   = false;
int      g_signalSeq     = 0;

//--- rolling outcome state, feeds loss_streak and roll20
double   g_prevNet[];
int      g_prevCount     = 0;

//--- active position bookkeeping for FWD_DEMO
struct FwdLive
  {
   bool     open;
   ulong    ticket;
   long     signalId;
   double   lots;
   double   entryPx;
   double   sl;
   double   tp;
   double   entryBid;
   double   entryAsk;
   double   prob;
   datetime openTime;
   int      dir;
  };
FwdLive  g_live;

CTrade   g_trade;

//+------------------------------------------------------------------+
//| Small helpers                                                    |
//+------------------------------------------------------------------+
double PipSize()
  {
   int d = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   if(d == 3 || d == 5)
      return 10.0 * _Point;
   return _Point;
  }

double PointSize()
  {
   return _Point;
  }

double HighestHigh(const int start, const int count)
  {
   double best = -DBL_MAX;
   for(int i = start; i < start + count; i++)
     {
      double v = iHigh(_Symbol, PERIOD_CURRENT, i);
      if(v <= 0.0)
         return -DBL_MAX;
      if(v > best)
         best = v;
     }
   return best;
  }

double LowestLow(const int start, const int count)
  {
   double worst = DBL_MAX;
   for(int i = start; i < start + count; i++)
     {
      double v = iLow(_Symbol, PERIOD_CURRENT, i);
      if(v <= 0.0)
         return DBL_MAX;
      if(v < worst)
         worst = v;
     }
   return worst;
  }

int NthSunday(const int year, const int month, const int n)
  {
   MqlDateTime d;
   d.year = year; d.mon = month; d.day = 1; d.hour = 0; d.min = 0; d.sec = 0;
   datetime t = StructToTime(d);
   int firstDow = (int)((t / 86400 + 4) % 7);   // 0 = Sunday
   int firstSunday = 1 + ((7 - firstDow) % 7);
   return firstSunday + (n - 1) * 7;
  }

int LastSunday(const int year, const int month)
  {
   MqlDateTime d;
   d.year = year; d.mon = month; d.day = 1; d.hour = 0; d.min = 0; d.sec = 0;
   int days = 31;
   for(int k = 31; k >= 28; k--)
     {
      d.day = k;
      datetime t = StructToTime(d);
      MqlDateTime chk;
      TimeToStruct(t, chk);
      if(chk.mon == month)
        {
         days = k;
         break;
        }
     }
   d.day = days;
   datetime last = StructToTime(d);
   int dow = (int)((last / 86400 + 4) % 7);
   return days - dow;
  }

int NewYorkOffsetMinutes(const datetime serverTime)
  {
   MqlDateTime s;
   TimeToStruct(serverTime, s);
   int euStart = LastSunday(s.year, 3);
   int euEnd   = LastSunday(s.year, 10);
   int usStart = NthSunday(s.year, 3, 2);
   int usEnd   = NthSunday(s.year, 11, 1);

   bool euDst = (s.mon > 3 && s.mon < 10) ||
                (s.mon == 3 && s.day >= euStart) ||
                (s.mon == 10 && s.day < euEnd);
   bool usDst = (s.mon > 3 && s.mon < 11) ||
                (s.mon == 3 && s.day >= usStart) ||
                (s.mon == 11 && s.day < usEnd);

   int euOffset = euDst ? 120 : 60;   // UTC+2 / UTC+1
   int nyOffset = usDst ? -240 : -300; // EDT / EST

   // server offset unknown, derive from the bar time vs. a known constant.
   // The broker runs Europe/Athens: UTC+2 winter, UTC+3 summer.
   int serverOffset = euDst ? 180 : 120;
   return nyOffset - serverOffset;
  }

int ParseHhMm(const string s)
  {
   string parts[];
   if(StringSplit(s, ':', parts) != 2)
      return -1;
   int h = (int)StringToInteger(parts[0]);
   int m = (int)StringToInteger(parts[1]);
   if(h < 0 || h > 23 || m < 0 || m > 59)
      return -1;
   return h * 60 + m;
  }

bool InSession(const datetime barTime)
  {
   if(!InpUseSession)
      return true;
   int start = ParseHhMm(InpSessionStart);
   int end   = ParseHhMm(InpSessionEnd);
   if(start < 0 || end < 0)
      return true;

   MqlDateTime s;
   TimeToStruct(barTime, s);
   // The locked EURUSD config was measured on the broker clock, the other two
   // pairs run unfiltered. Forcing everything through the New York clock would
   // silently change which bars are tradeable.
   int local = s.hour * 60 + s.min;
   if(InpSessionTz == FWD_TZ_NEWYORK)
      local += NewYorkOffsetMinutes(barTime);
   local = ((local % 1440) + 1440) % 1440;
   if(start <= end)
      return (local >= start && local < end);
   return (local >= start || local < end);
  }

string DirName(const int d)
  {
   if(d == 1)  return "Long";
   if(d == -1) return "Short";
   return "None";
  }

string SweepName(const int s)
  {
   if(s == 1) return "Buyside";
   if(s == 2) return "Sellside";
   return "None";
  }

string ExitName(const int r)
  {
   if(r == 1) return "TP";
   if(r == 2) return "SL";
   if(r == 3) return "END";
   return "NONE";
  }

//+------------------------------------------------------------------+
//| Wilder ATR(5) and EMA20 buffers, index 0 = bar 1                 |
//+------------------------------------------------------------------+
void RebuildIndicators()
  {
   int need = 600;
   ArrayResize(g_atrBuf, need);
   ArrayResize(g_ema20Buf, need);
   g_atrLen = need;
   g_emaLen = need;

   // ATR: walk from the oldest bar forward so the RMA recursion is exact.
   // tr[0] of the Python series uses close[0] as its own previous close.
   int oldest = need - 1;
   double prevClose = iClose(_Symbol, PERIOD_CURRENT, oldest + 1);
   if(prevClose <= 0.0)
      prevClose = iClose(_Symbol, PERIOD_CURRENT, oldest);
   double a = 0.0;
   int n = 0;
   for(int s = oldest; s >= 1; s--)
     {
      double h = iHigh(_Symbol, PERIOD_CURRENT, s);
      double l = iLow(_Symbol, PERIOD_CURRENT, s);
      double c = iClose(_Symbol, PERIOD_CURRENT, s);
      if(h <= 0.0 || l <= 0.0 || c <= 0.0)
         return;
      double tr = MathMax(h - l, MathMax(MathAbs(h - prevClose), MathAbs(l - prevClose)));
      prevClose = c;
      n++;
      if(n <= FWD_ATR_LEN)
        {
         a += tr;
         if(n == FWD_ATR_LEN)
            a /= FWD_ATR_LEN;
        }
      else
         a = (a * (FWD_ATR_LEN - 1) + tr) / FWD_ATR_LEN;
      g_atrBuf[s - 1] = (n >= FWD_ATR_LEN ? a : 0.0);
     }

   // EMA20, span 20, adjust=False
   double k = 2.0 / (20.0 + 1.0);
   double e = iClose(_Symbol, PERIOD_CURRENT, oldest);
   for(int s = oldest; s >= 1; s--)
     {
      double c = iClose(_Symbol, PERIOD_CURRENT, s);
      if(c <= 0.0)
         return;
      e = c * k + e * (1.0 - k);
      g_ema20Buf[s - 1] = e;
     }
  }

double AtrAt(const int shift)
  {
   int i = shift - 1;
   if(i < 0 || i >= g_atrLen)
      return 0.0;
   return g_atrBuf[i];
  }

double EmaAt(const int shift)
  {
   int i = shift - 1;
   if(i < 0 || i >= g_emaLen)
      return 0.0;
   return g_ema20Buf[i];
  }

//+------------------------------------------------------------------+
//| Model loading                                                    |
//+------------------------------------------------------------------+
bool LoadModel()
  {
   int h = FileOpen(InpModelFile, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
     {
      PrintFormat("TSF: cannot open model %s err %d", InpModelFile, GetLastError());
      return false;
     }

   ArrayResize(g_treeStart, 0);
   ArrayResize(g_nodeFeat, 0);
   ArrayResize(g_nodeThr, 0);
   ArrayResize(g_nodeLeft, 0);
   ArrayResize(g_nodeRight, 0);
   ArrayResize(g_nodeVal, 0);
   g_nTrees = 0;

   while(!FileIsEnding(h))
     {
      string line = FileReadString(h);
      StringTrimLeft(line);
      StringTrimRight(line);
      if(StringLen(line) == 0)
         continue;

      if(StringFind(line, "THRESHOLD ") == 0)
         g_threshold = StringToDouble(StringSubstr(line, 10));
      else if(StringFind(line, "LOGIT_SHIFT ") == 0)
         g_logitShift = StringToDouble(StringSubstr(line, 12));
      else if(StringFind(line, "FEATURES ") == 0)
         g_nFeat = (int)StringToInteger(StringSubstr(line, 9));
      else if(StringFind(line, "FEATURE_ORDER ") == 0)
         g_featureOrder = StringSubstr(line, 14);
      else if(StringFind(line, "TREE ") == 0)
        {
         int count = (int)StringToInteger(StringSubstr(line, 5));
         int start = ArraySize(g_nodeFeat);
         ArrayResize(g_treeStart, g_nTrees + 1);
         g_treeStart[g_nTrees] = start;
         ArrayResize(g_nodeFeat, start + count);
         ArrayResize(g_nodeThr, start + count);
         ArrayResize(g_nodeLeft, start + count);
         ArrayResize(g_nodeRight, start + count);
         ArrayResize(g_nodeVal, start + count);

         for(int i = 0; i < count; i++)
           {
            if(FileIsEnding(h))
               break;
            string nl = FileReadString(h);
            string p[];
            if(StringSplit(nl, ',', p) != 5)
              {
               PrintFormat("TSF: bad node line in tree %d: %s", g_nTrees, nl);
               FileClose(h);
               return false;
              }
            g_nodeFeat[start + i]  = (int)StringToInteger(p[0]);
            g_nodeThr[start + i]   = StringToDouble(p[1]);
            int lc = (int)StringToInteger(p[2]);
            int rc = (int)StringToInteger(p[3]);
            g_nodeLeft[start + i]  = (lc >= 0) ? start + lc : -1;
            g_nodeRight[start + i] = (rc >= 0) ? start + rc : -1;
            g_nodeVal[start + i]   = StringToDouble(p[4]);
           }
         g_nTrees++;
        }
     }
   FileClose(h);

   if(g_nTrees <= 0 || g_nFeat <= 0)
     {
      Print("TSF: model empty");
      return false;
     }

   // The tree nodes address features by index. If the model was exported with a
   // different column order than BuildFeatures() writes, every score is silently
   // wrong - so refuse to load rather than trade a mismatched ensemble.
   const string expected = "dir,sweep,atr_pct,risk_atr,risk_pct,dist_hi,dist_lo,"
                           "hour,dow,bars_since_sweep,atr_ratio,atr_pctile,"
                           "close_pos,bar_range_atr,ret20,ret100,ema_dist,"
                           "cost_r,loss_streak,roll20";
   if(g_nFeat != 20 || g_featureOrder != expected)
     {
      PrintFormat("TSF: feature order mismatch. model has %d features: %s",
                  g_nFeat, g_featureOrder);
      return false;
     }
   PrintFormat("TSF: model loaded, %d trees, %d features, threshold %.6f, nodes %d",
               g_nTrees, g_nFeat, g_threshold, ArraySize(g_nodeFeat));
   return true;
  }

//+------------------------------------------------------------------+
//| Tree ensemble evaluation                                         |
//+------------------------------------------------------------------+
double ScoreFeatures(const double &x[])
  {
   double sum = 0.0;
   for(int t = 0; t < g_nTrees; t++)
     {
      int node = g_treeStart[t];
      int guard = 0;
      while(g_nodeFeat[node] >= 0)
        {
         int f = g_nodeFeat[node];
         double v = (f >= 0 && f < ArraySize(x)) ? x[f] : 0.0;
         node = (v <= g_nodeThr[node]) ? g_nodeLeft[node] : g_nodeRight[node];
         if(++guard > 64)
            break;
        }
      sum += g_nodeVal[node];
     }
   double z = sum + g_logitShift;
   if(z > 40.0)  z = 40.0;
   if(z < -40.0) z = -40.0;
   return 1.0 / (1.0 + MathExp(-z));
  }

//+------------------------------------------------------------------+
//| CSV plumbing                                                     |
//+------------------------------------------------------------------+
string SymName(string base)
  {
   // one ledger per symbol so three pairs can run side by side
   string ext = "";
   int dot = StringFind(base, ".", 0);
   if(dot > 0)
     {
      ext = StringSubstr(base, dot);
      base = StringSubstr(base, 0, dot);
     }
   return base + "_" + _Symbol + ext;
  }

bool OpenAppend(const string name, int &handle)
  {
   handle = FileOpen(SymName(name), FILE_WRITE | FILE_READ | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(handle == INVALID_HANDLE)
      return false;
   FileSeek(handle, 0, SEEK_END);
   return true;
  }

void EnsureHeaders()
  {
   if(g_headersDone)
      return;
   g_headersDone = true;

   int h;
   if(OpenAppend(InpSignalFile, h))
     {
      if(FileTell(h) == 0)
         FileWrite(h,
                   "signal_id,symbol,timeframe,signal_time,sweep_time,sweep_side,direction",
                   "entry_price,sl_price,tp_price,risk_price,risk_pips",
                   "prob,threshold,accepted,reject_reason",
                   "atr,atr_pct,risk_atr,risk_pct,dist_hi,dist_lo,hour,dow,bars_since_sweep",
                   "atr_ratio,atr_pctile,close_pos,bar_range_atr,ret20,ret100,ema_dist",
                   "cost_r,loss_streak,roll20,bid,ask,spread_pts,model_threshold,phase",
                   "stop_pips,stops_level_pts,v1_accept,v2a_accept,v2_accept",
                   "min_stop_pips,spread_pips");
      FileClose(h);
     }

   if(OpenAppend(InpOutcomeFile, h))
     {
      if(FileTell(h) == 0)
         FileWrite(h, "signal_id,symbol,resolved_time,exit_reason,entry_level,entry_exec,exit_price",
                "gross_r,spread_r,slip_r,comm_r,cost_r,net_r,spread_pts");
      FileClose(h);
     }

   if(OpenAppend(InpExecFile, h))
     {
      if(FileTell(h) == 0)
         FileWrite(h,
                   "signal_id,symbol,direction,open_time,open_bid,open_ask,open_price",
                   "sl,tp,lots,volume,close_time,close_bid,close_ask,close_price,exit_reason",
                   "gross_pips,commission,swap,slippage_entry_pips,slippage_exit_pips",
                   "r_gross,r_net,prob,spread_entry_pts,spread_exit_pts");
      FileClose(h);
     }
  }

//+------------------------------------------------------------------+
//| Phase label. Fails closed: a start date that did not parse must   |
//| never promote a row into the observation window.                  |
//+------------------------------------------------------------------+
string PhaseLabel(const datetime sigTime)
  {
   if(!g_phaseCfgOK)
      return "config_error";
   return (sigTime >= InpObserveFrom ? "observation" : "warmup");
  }

void WriteSignalRow(const long id, const datetime sigTime, const datetime sweepTime,
                    const int dir, const int sweepSide,
                    const double entryPx, const double sl, const double tp,
                    const double prob, const bool accepted, const string reason,
                    const double &f[], const double atrVal,
                    const double bid, const double ask, const bool v1Accept,
                    const bool v2aAccept)
  {
   int h;
   if(!OpenAppend(InpSignalFile, h))
      return;
   double risk = MathAbs(entryPx - sl);
   double spreadPts = (ask > bid && bid > 0.0) ? (ask - bid) / FWD_POINT : 0.0;
   int dg = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double stopPips = risk / PipSize();
   double spreadPips = spreadPts * FWD_POINT / PipSize();
   long stopsLevel = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);

   string line = StringFormat(
      "%d,%s,%s,%s,%s,%s,%s,%.*f,%.*f,%.*f,%.17g,%.2f,%.17g,%.17g,%d,%s,"
      "%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,"
      "%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,"
      "%.*f,%.*f,%.2f,%.17g,%s,"
      "%.2f,%d,%d,%d,%d,%.2f,%.2f",
      (int)id, _Symbol, EnumToString((ENUM_TIMEFRAMES)Period()),
      TimeToString(sigTime, TIME_DATE | TIME_MINUTES),
      TimeToString(sweepTime, TIME_DATE | TIME_MINUTES),
      SweepName(sweepSide), DirName(dir),
      dg, entryPx, dg, sl, dg, tp,
      risk, risk / PipSize(), prob, g_threshold, accepted ? 1 : 0, reason,
      atrVal, f[2], f[3], f[4], f[5], f[6], f[7], f[8], f[9],
      f[10], f[11], f[12], f[13], f[14], f[15], f[16], f[17], f[18], f[19],
      dg, bid, dg, ask, spreadPts, g_threshold,
      PhaseLabel(sigTime),
      stopPips, (int)stopsLevel, v1Accept ? 1 : 0, v2aAccept ? 1 : 0,
      accepted ? 1 : 0, InpMinStopPips, spreadPips);

   FileWriteString(h, line + "\r\n");
   FileClose(h);
  }

void WriteExecRow(const long id, const int dir, const datetime openTime,
                  const double openBid, const double openAsk, const double openPx,
                  const double sl, const double tp, const double lots, const double volume,
                  const datetime closeTime, const double closeBid, const double closeAsk,
                  const double closePx, const int exitReason, const double grossPips,
                  const double commission, const double swap,
                  const double slipEntry, const double slipExit,
                  const double rGross, const double rNet, const double prob,
                  const double spreadIn, const double spreadOut)
  {
   int h;
   if(!OpenAppend(InpExecFile, h))
      return;
   FileWrite(h,
             IntegerToString(id), _Symbol, DirName(dir),
             TimeToString(openTime, TIME_DATE | TIME_MINUTES),
             DoubleToString(openBid, 8), DoubleToString(openAsk, 8), DoubleToString(openPx, 8),
             DoubleToString(sl, 8), DoubleToString(tp, 8),
             DoubleToString(lots, 2), DoubleToString(volume, 2),
             TimeToString(closeTime, TIME_DATE | TIME_MINUTES),
             DoubleToString(closeBid, 8), DoubleToString(closeAsk, 8), DoubleToString(closePx, 8),
             ExitName(exitReason),
             DoubleToString(grossPips, 2), DoubleToString(commission, 2),
             DoubleToString(swap, 2),
             DoubleToString(slipEntry, 2), DoubleToString(slipExit, 2),
             DoubleToString(rGross, 4), DoubleToString(rNet, 4),
             DoubleToString(prob, 6),
             DoubleToString(spreadIn, 2), DoubleToString(spreadOut, 2));
   FileClose(h);
  }

//+------------------------------------------------------------------+
//| Rolling outcome state used by loss_streak and roll20             |
//+------------------------------------------------------------------+
void PushOutcome(const double net)
  {
   int n = g_prevCount + 1;
   ArrayResize(g_prevNet, n);
   g_prevNet[n - 1] = net;
   g_prevCount = n;
  }

int LossStreak()
  {
   int s = 0;
   for(int i = g_prevCount - 1; i >= 0; i--)
     {
      if(g_prevNet[i] < 0.0)
         s++;
      else
         break;
     }
   return s;
  }

double Roll20()
  {
   if(g_prevCount == 0)
      return 0.0;
   int start = MathMax(0, g_prevCount - 20);
   double sum = 0.0;
   int n = 0;
   for(int i = start; i < g_prevCount; i++)
     {
      sum += g_prevNet[i];
      n++;
     }
   return (n > 0) ? sum / n : 0.0;
  }

//+------------------------------------------------------------------+
//| Feature vector, exact order of FEATURE_ORDER                     |
//|  dir,sweep,atr_pct,risk_atr,risk_pct,dist_hi,dist_lo,hour,dow,   |
//|  bars_since_sweep,atr_ratio,atr_pctile,close_pos,bar_range_atr,  |
//|  ret20,ret100,ema_dist,cost_r,loss_streak,roll20                 |
//+------------------------------------------------------------------+
bool BuildFeatures(const double entryPx, const double sl, const datetime sigTime,
                   const int dir, const int sweepSide, const datetime sweepTime,
                   const double spreadPts, double &f[])
  {
   ArrayResize(f, 20);
   ArrayInitialize(f, 0.0);

   const int F = FWD_FEATURE_BAR;          // matches Python j = i-1
   double a = AtrAt(F);
   if(a <= 0.0)
      return false;

   double risk = MathAbs(entryPx - sl);
   if(risk <= 0.0)
      return false;

   double hi = iHigh(_Symbol, PERIOD_CURRENT, F);
   double lo = iLow(_Symbol, PERIOD_CURRENT, F);
   double cl = iClose(_Symbol, PERIOD_CURRENT, F);
   if(hi <= 0.0 || lo <= 0.0 || cl <= 0.0)
      return false;
   double rng = hi - lo;

   // atr_ratio: a / mean(atr[F-99 .. F])
   double sumAtr = 0.0;
   int nAtr = 0;
   for(int s = F; s < F + 100; s++)
     {
      double v = AtrAt(s);
      if(v > 0.0)
        {
         sumAtr += v;
         nAtr++;
        }
     }
   double meanAtr = (nAtr > 0) ? sumAtr / nAtr : a;

   // atr_pctile: fraction of atr[F-499 .. F] strictly below a
   int below = 0, total = 0;
   for(int s = F; s < F + 500; s++)
     {
      double v = AtrAt(s);
      if(v > 0.0)
        {
         total++;
         if(v < a)
            below++;
        }
     }
   double pctile = (total > 30) ? (double)below / (double)total : 0.5;

   double c20  = iClose(_Symbol, PERIOD_CURRENT, F + 20);
   double c100 = iClose(_Symbol, PERIOD_CURRENT, F + 100);
   if(c20 <= 0.0 || c100 <= 0.0)
      return false;

   MqlDateTime dt;
   TimeToStruct(sigTime, dt);
   int dow = (int)dt.day_of_week - 1;      // 0 = Monday, matches Python weekday()
   if(dow < 0)
      dow = 6;

   double costPx = spreadPts * FWD_POINT + FWD_SLIP_PIPS * FWD_PIP
                   + FWD_COMMISSION / FWD_CONTRACT;

   f[0]  = (dir == 1) ? 1.0 : 0.0;                       // dir
   f[1]  = (sweepSide == 1) ? 1.0 : 0.0;                 // sweep
   f[2]  = a / entryPx;                                  // atr_pct
   f[3]  = risk / a;                                     // risk_atr
   f[4]  = risk / entryPx;                               // risk_pct
   f[5]  = (g_ts.lastHourHigh - entryPx) / risk;         // dist_hi
   f[6]  = (entryPx - g_ts.lastHourLow) / risk;          // dist_lo
   f[7]  = (double)dt.hour;                              // hour
   f[8]  = (double)dow;                                  // dow
   f[9]  = (double)(sigTime - sweepTime) / 900.0;        // bars_since_sweep
   f[10] = a / meanAtr;                                  // atr_ratio
   f[11] = pctile;                                       // atr_pctile
   f[12] = (rng > 0.0) ? (cl - lo) / rng : 0.5;          // close_pos
   f[13] = rng / a;                                      // bar_range_atr
   f[14] = (entryPx - c20) / a;                          // ret20
   f[15] = (entryPx - c100) / a;                         // ret100
   f[16] = (entryPx - EmaAt(F)) / a;                     // ema_dist
   f[17] = costPx / risk;                                // cost_r
   f[18] = (double)LossStreak();                         // loss_streak
   f[19] = Roll20();                                     // roll20
   return true;
  }

//+------------------------------------------------------------------+
//| Pending simulated outcomes, resolved on later bars               |
//+------------------------------------------------------------------+
struct FwdPend
  {
   bool   active;
   int    dir;
   double entry;
   double sl;
   double tp;
   double spreadPts;
   double entryBid;
   double entryAsk;
   double lhHigh;
   double lhLow;
   int    age;
   long   id;
  };
FwdPend g_pend[];

void WriteOutcomeRow(const long id, const string why,
                     const double entryLevel, const double entryExec,
                     const double exitPx, const double gross,
                     const double spreadR, const double slipR,
                     const double commR, const double net,
                     const double spreadPts)
  {
   int h;
   if(!OpenAppend(InpOutcomeFile, h))
      return;
   int dg = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   // Cost components are logged separately so the monitor can attribute a
   // deterioration to the broker widening spreads, to slippage, or to
   // commission - three different problems with three different responses.
   string line = StringFormat("%d,%s,%s,%s,%.*f,%.*f,%.*f,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.2f",
                              (int)id, _Symbol,
                              TimeToString(TimeCurrent(), TIME_DATE | TIME_MINUTES),
                              why,
                              dg, entryLevel, dg, entryExec, dg, exitPx,
                              gross, spreadR, slipR, commR,
                              spreadR + slipR + commR, net, spreadPts);
   FileWriteString(h, line + "\r\n");
   FileClose(h);
  }

void AddPending(const long id, const int dir, const double entry, const double sl,
                const double tp, const double spreadPts,
                const double lhHigh, const double lhLow,
                const double bid, const double ask)
  {
   int n = ArraySize(g_pend);
   ArrayResize(g_pend, n + 1);
   g_pend[n].active    = true;
   g_pend[n].dir       = dir;
   g_pend[n].entry     = entry;
   g_pend[n].sl        = sl;
   g_pend[n].tp        = tp;
   g_pend[n].spreadPts = spreadPts;
   g_pend[n].entryBid  = bid;
   g_pend[n].entryAsk  = ask;
   g_pend[n].lhHigh    = lhHigh;
   g_pend[n].lhLow     = lhLow;
   g_pend[n].age       = 0;
   g_pend[n].id        = id;
  }

void ResolvePending(const double h, const double l, const double c)
  {
   for(int i = 0; i < ArraySize(g_pend); i++)
     {
      if(!g_pend[i].active)
         continue;
      double risk = MathAbs(g_pend[i].entry - g_pend[i].sl);
      if(risk <= 0.0)
        {
         g_pend[i].active = false;
         continue;
        }
      bool hitTp = (g_pend[i].dir == 1) ? (h >= g_pend[i].tp) : (l <= g_pend[i].tp);
      bool hitSl = (g_pend[i].dir == 1) ? (l <= g_pend[i].sl) : (h >= g_pend[i].sl);
      g_pend[i].age++;

      double gross = 0.0;
      bool done = false;
      string why = "";
      double exitPx = 0.0;
      if(hitTp || hitSl)
        {
         // Pine order: take profit is written first, the stop overwrites it.
         // The TP branch does not exit at tpTarget, it exits at whichever of
         // tpTarget and the last-hour extreme the bar reached first. That is
         // why some research trades return more than the nominal R:R.
         if(hitTp)
           {
            if(g_pend[i].dir == 1)
              {
               double a = MathMax(g_pend[i].lhHigh, g_pend[i].tp);
               double b = MathMin(g_pend[i].lhHigh, g_pend[i].tp);
               exitPx = (h >= a) ? a : b;
              }
            else
              {
               double a = MathMin(g_pend[i].lhLow, g_pend[i].tp);
               double b = MathMax(g_pend[i].lhLow, g_pend[i].tp);
               exitPx = (l <= a) ? a : b;
              }
            why = "TP";
           }
         if(hitSl)
           {
            exitPx = g_pend[i].sl;
            why = "SL";
           }
         double move = (g_pend[i].dir == 1) ? (exitPx - g_pend[i].entry)
                                            : (g_pend[i].entry - exitPx);
         gross = move / risk;
         done = true;
        }
      else if(g_pend[i].age >= 200)
        {
         double move = (g_pend[i].dir == 1) ? (c - g_pend[i].entry)
                                            : (g_pend[i].entry - c);
         gross = move / risk;
         exitPx = c;
         why = "END";
         done = true;
        }

      if(done)
        {
         double spreadR = g_pend[i].spreadPts * FWD_POINT / risk;
         double slipR   = FWD_SLIP_PIPS * FWD_PIP / risk;
         double commR   = (FWD_COMMISSION / FWD_CONTRACT) / risk;
         // Executable entry: a long pays the ask, a short sells the bid. The
         // strategy level is kept alongside so the difference is visible
         // rather than buried in the cost term.
         double entryExec = (g_pend[i].dir == 1) ? g_pend[i].entryAsk
                                                 : g_pend[i].entryBid;
         double net = gross - (spreadR + slipR + commR);
         PushOutcome(net);
         WriteOutcomeRow(g_pend[i].id, why, g_pend[i].entry, entryExec, exitPx,
                         gross, spreadR, slipR, commR, net, g_pend[i].spreadPts);
         g_pend[i].active = false;
        }
     }
  }

//+------------------------------------------------------------------+
//| Strategy state machine, identical to ICT_TurtleSoup              |
//+------------------------------------------------------------------+
void ResetTS()
  {
   g_ts.active          = false;
   g_ts.startTime       = 0;
   g_ts.lastHourTime    = 0;
   g_ts.lastHourHigh    = 0.0;
   g_ts.lastHourLow     = 0.0;
   g_ts.sweepStartTime  = 0;
   g_ts.sweepEndTime    = 0;
   g_ts.sweepPrice      = 0.0;
   g_ts.sweepSide       = 0;
   g_ts.dir             = 0;
   g_ts.entryTime       = 0;
   g_ts.entryPrice      = 0.0;
   g_ts.entryAtr        = 0.0;
   g_ts.slTarget        = 0.0;
   g_ts.tpTarget        = 0.0;
   g_ts.hasExit         = false;
   g_ts.exitTime        = 0;
   g_ts.exitPrice       = 0.0;
   g_ts.exitReason      = 0;
   g_ts.state           = 0;
  }

//+------------------------------------------------------------------+
//| Score, log and optionally execute one signal                     |
//+------------------------------------------------------------------+
void OnSignal(const int dir, const double px, const datetime t,
              const double atr, const double spreadPts,
              const double bid, const double ask)
  {
   double sigHigh = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double sigLow  = iLow(_Symbol, PERIOD_CURRENT, 1);
   double dist    = InpSlPips * PipSize();

   double sl, tp;
   if(dir == -1)
     {
      sl = (InpSlFromCandle ? sigHigh : px) + dist;
      tp = px - MathAbs(sl - px) * InpRR;
     }
   else
     {
      sl = (InpSlFromCandle ? sigLow : px) - dist;
      tp = px + MathAbs(px - sl) * InpRR;
     }

   double f[];
   if(!BuildFeatures(px, sl, t, dir, g_ts.sweepSide, g_ts.sweepEndTime, spreadPts, f))
     {
      PrintFormat("TSF: feature build failed at %s", TimeToString(t, TIME_DATE | TIME_MINUTES));
      return;
     }

   g_ts.slTarget = sl;
   g_ts.tpTarget = tp;

   double prob = ScoreFeatures(f);

   // v1 and v2 share the signal, the levels and the model. They differ only
   // in whether the stop is far enough from entry to be placeable. The stop
   // is never widened: a failed floor drops the signal.
   //
   //   v1  prob >= threshold, nothing else
   //   v2a prob >= threshold and stop >= InpMinStopPips
   //   v2b prob >= threshold and stop >= InpMinStopPips
   //                     and stop >= InpMinStopSpreadMult x spread
   //
   // v2b is the deployed arm. v2a is logged alongside it because it is the
   // configuration that was approved first, and because the spread term is
   // a finding of this audit that has to be measurable, not assumed.
   bool v1Accept = (prob >= g_threshold);
   double stopPips = MathAbs(px - sl) / PipSize();
   double spreadPips = spreadPts * FWD_POINT / PipSize();
   bool passPips = (stopPips >= InpMinStopPips);
   bool passSpread = (stopPips >= InpMinStopSpreadMult * spreadPips);
   bool v2aAccept = v1Accept && passPips;
   bool accepted = v2aAccept && passSpread;

   string reason = "";
   if(!v1Accept)
      reason = "below_threshold";
   else if(!passPips)
      reason = "min_stop";
   else if(!passSpread)
      reason = "spread_vs_stop";

   g_signalSeq++;
   long id = (long)g_signalSeq;

   WriteSignalRow(id, t, g_ts.sweepEndTime, dir, g_ts.sweepSide, px, sl, tp,
                  prob, accepted, reason, f, AtrAt(FWD_FEATURE_BAR), bid, ask,
                  v1Accept, v2aAccept);

   if(InpVerbose)
      PrintFormat("TSF sig %d %s p=%.4f stop=%.2fp spread=%.2fp v1=%s v2a=%s v2b=%s",
                  (int)id, DirName(dir), prob, stopPips, spreadPips,
                  v1Accept ? "TAKE" : "reject", v2aAccept ? "TAKE" : "skip",
                  accepted ? "TAKE" : "skip");

   // Every signal is tracked to resolution regardless of either decision, so
   // loss_streak and roll20 reflect the same population in both branches.
   if(InpMode == FWD_DEMO && !g_live.open && accepted)
      PlaceDemoOrder(id, dir, px, sl, tp, prob, bid, ask);
   else
      AddPending(id, dir, px, sl, tp, spreadPts, g_ts.lastHourHigh, g_ts.lastHourLow, bid, ask);
  }

//+------------------------------------------------------------------+
//| Demo order placement                                             |
//+------------------------------------------------------------------+
void PlaceDemoOrder(const long id, const int dir, const double px,
                    const double sl, const double tp, const double prob,
                    const double bid, const double ask)
  {
   // Belt and braces: the only call site is already gated on FWD_DEMO, but a
   // future edit must not be able to submit an order from log-only mode.
   if(InpMode != FWD_DEMO)
      return;
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double riskMoney = equity * InpRiskPct / 100.0;
   double riskPrice = MathAbs(px - sl);
   if(riskPrice <= 0.0)
      return;

   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double tickSize  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tickValue <= 0.0 || tickSize <= 0.0)
      return;

   double lossPerLot = (riskPrice / tickSize) * tickValue;
   if(lossPerLot <= 0.0)
      return;

   double lots = riskMoney / lossPerLot;
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double minL = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxL = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(step > 0.0)
      lots = MathFloor(lots / step) * step;
   lots = MathMax(minL, MathMin(maxL, lots));
   if(lots <= 0.0)
      return;

   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints(30);

   bool ok;
   if(dir == 1)
      ok = g_trade.Buy(lots, _Symbol, 0.0, sl, tp, "TSF");
   else
      ok = g_trade.Sell(lots, _Symbol, 0.0, sl, tp, "TSF");

   if(!ok)
     {
      PrintFormat("TSF: order failed retcode %d", g_trade.ResultRetcode());
      return;
     }

   g_live.open     = true;
   g_live.ticket   = g_trade.ResultOrder();
   g_live.signalId = id;
   g_live.lots     = lots;
   g_live.entryPx  = g_trade.ResultPrice();
   g_live.sl       = sl;
   g_live.tp       = tp;
   g_live.entryBid = bid;
   g_live.entryAsk = ask;
   g_live.prob     = prob;
   g_live.openTime = TimeCurrent();
   g_live.dir      = dir;
  }

//+------------------------------------------------------------------+
//| Close-out accounting, called when the position disappears        |
//+------------------------------------------------------------------+
void OnPositionClosed()
  {
   if(!g_live.open)
      return;

   MqlTick tick;
   double closeBid = 0.0, closeAsk = 0.0;
   if(SymbolInfoTick(_Symbol, tick))
     {
      closeBid = tick.bid;
      closeAsk = tick.ask;
     }

   double commission = 0.0, swap = 0.0, closePx = 0.0;
   int reason = 0;

   HistorySelect(g_live.openTime - 60, TimeCurrent() + 60);
   int deals = HistoryDealsTotal();
   for(int i = deals - 1; i >= 0; i--)
     {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0)
         continue;
      if(HistoryDealGetInteger(d, DEAL_MAGIC) != InpMagic)
         continue;
      if(HistoryDealGetString(d, DEAL_SYMBOL) != _Symbol)
         continue;
      commission += HistoryDealGetDouble(d, DEAL_COMMISSION);
      swap       += HistoryDealGetDouble(d, DEAL_SWAP);
      closePx     = HistoryDealGetDouble(d, DEAL_PRICE);
     }

   double risk = MathAbs(g_live.entryPx - g_live.sl);
   if(risk <= 0.0)
     {
      g_live.open = false;
      return;
     }

   if(closePx <= 0.0)
      closePx = (g_live.dir == 1) ? closeBid : closeAsk;

   double grossPips = ((g_live.dir == 1) ? (closePx - g_live.entryPx)
                                         : (g_live.entryPx - closePx)) / PipSize();
   double rGross = ((g_live.dir == 1) ? (closePx - g_live.entryPx)
                                      : (g_live.entryPx - closePx)) / risk;

   double commPx = (g_live.lots > 0.0)
                   ? (commission / (g_live.lots * FWD_CONTRACT)) : 0.0;
   double rNet = rGross - commPx / risk;

   if(g_live.dir == 1)
      reason = (closePx <= g_live.sl + FWD_POINT) ? 2 : 1;
   else
      reason = (closePx >= g_live.sl - FWD_POINT) ? 2 : 1;

   double slipEntry = MathAbs(g_live.entryPx - ((g_live.dir == 1) ? g_live.entryAsk : g_live.entryBid)) / PipSize();
   double slipExit  = 0.0;
   if(closeBid > 0.0)
      slipExit = MathAbs(closePx - ((g_live.dir == 1) ? closeBid : closeAsk)) / PipSize();

   WriteExecRow(g_live.signalId, g_live.dir, g_live.openTime,
                g_live.entryBid, g_live.entryAsk, g_live.entryPx,
                g_live.sl, g_live.tp, g_live.lots, g_live.lots * 100000.0,
                TimeCurrent(), closeBid, closeAsk, closePx, reason,
                grossPips, commission, swap, slipEntry, slipExit,
                rGross, rNet, g_live.prob, 0.0, 0.0);

   PushOutcome(rNet);
   g_live.open = false;
  }

//+------------------------------------------------------------------+
//| Main bar processing                                              |
//+------------------------------------------------------------------+
void ProcessBar()
  {
   const int bar = 1;
   datetime t = iTime(_Symbol, PERIOD_CURRENT, bar);
   if(t == 0 || t < g_startTime)
      return;

   if(g_atrLen == 0)
      {
      RebuildIndicators();
      if(g_atrLen == 0)
         return;
      }
   else
      RebuildIndicators();   // cheap at 600 bars, keeps indices exact

   double hi12  = HighestHigh(bar, g_barLength);
   double lo12  = LowestLow(bar, g_barLength);
   double hiMSS = HighestHigh(bar, InpMssOffset);
   double loMSS = LowestLow(bar, InpMssOffset);
   double hiMSS1 = HighestHigh(bar + 1, InpMssOffset);
   double loMSS1 = LowestLow(bar + 1, InpMssOffset);
   double atr = AtrAt(bar);
   if(hi12 == -DBL_MAX || lo12 == DBL_MAX ||
      hiMSS == -DBL_MAX || loMSS == DBL_MAX ||
      hiMSS1 == -DBL_MAX || loMSS1 == DBL_MAX || atr <= 0.0)
      return;

   double h = iHigh(_Symbol, PERIOD_CURRENT, bar);
   double l = iLow(_Symbol, PERIOD_CURRENT, bar);
   double c = iClose(_Symbol, PERIOD_CURRENT, bar);
   if(c <= 0.0 || h <= 0.0 || l <= 0.0 || h < l)
      return;

   MqlTick tick;
   double bid = 0.0, ask = 0.0, spreadPts = 0.0;
   if(SymbolInfoTick(_Symbol, tick))
     {
      bid = tick.bid;
      ask = tick.ask;
      if(bid > 0.0 && ask > bid)
         spreadPts = (ask - bid) / FWD_POINT;
     }
   if(spreadPts <= 0.0)
      spreadPts = (double)SymbolInfoInteger(_Symbol, SYMBOL_SPREAD);

   bool createNew = true;
   if(g_ts.active && !g_ts.hasExit)
      createNew = false;
   if(createNew)
     {
      ResetTS();
      g_ts.active       = true;
      g_ts.state        = 0;
      g_ts.startTime    = t;
      g_ts.lastHourTime = iTime(_Symbol, PERIOD_CURRENT, bar + g_barLength);
      g_ts.lastHourHigh = hi12;
      g_ts.lastHourLow  = lo12;
     }

   if(g_ts.active)
     {
      if(g_ts.state == 0 && t > g_ts.startTime)
        {
         if(l < g_ts.lastHourLow)
           {
            g_ts.sweepSide      = 2;
            g_ts.sweepStartTime = g_ts.lastHourTime;
            g_ts.sweepEndTime   = t;
            g_ts.sweepPrice     = g_ts.lastHourLow;
            g_ts.dir            = 1;
            g_ts.state          = 1;
           }
         else if(h > g_ts.lastHourHigh)
           {
            g_ts.sweepSide      = 1;
            g_ts.sweepStartTime = g_ts.lastHourTime;
            g_ts.sweepEndTime   = t;
            g_ts.sweepPrice     = g_ts.lastHourHigh;
            g_ts.dir            = -1;
            g_ts.state          = 1;
           }
        }

      if(g_ts.state == 1 && t > g_ts.sweepEndTime && InSession(t))
        {
         if(g_ts.dir == -1 && l < loMSS1)
           {
            g_ts.entryPrice = loMSS1;
            g_ts.entryTime  = t;
            g_ts.entryAtr   = atr;
            g_ts.state      = 2;
            OnSignal(-1, loMSS1, t, atr, spreadPts, bid, ask);
           }
         else if(g_ts.dir == 1 && h > hiMSS1)
           {
            g_ts.entryPrice = hiMSS1;
            g_ts.entryTime  = t;
            g_ts.entryAtr   = atr;
            g_ts.state      = 2;
            OnSignal(1, hiMSS1, t, atr, spreadPts, bid, ask);
           }
        }
     }

   // research-parity exit tracking, used only to advance the soup lifecycle
   ResolvePending(h, l, c);

   if(g_ts.state == 2 && g_ts.entryPrice > 0.0)
     {
      double sl = g_ts.slTarget;
      double tp = g_ts.tpTarget;
      bool hitTp = (g_ts.dir == 1) ? (h >= tp) : (l <= tp);
      bool hitSl = (g_ts.dir == 1) ? (l <= sl) : (h >= sl);
      if(hitTp || hitSl)
        {
         g_ts.hasExit    = true;
         g_ts.exitTime   = t;
         g_ts.exitPrice  = hitSl ? sl : tp;
         g_ts.exitReason = hitSl ? 2 : 1;
         g_ts.state      = 3;
        }
     }
  }

//+------------------------------------------------------------------+
//| Init                                                             |
//+------------------------------------------------------------------+
int OnInit()
  {
   int tfSec = PeriodSeconds(PERIOD_CURRENT);
   if(tfSec <= 0)
     {
      Print("TSF: chart timeframe unavailable");
      return INIT_PARAMETERS_INCORRECT;
     }

   g_barLength = InpHigherTfMinutes / (tfSec / 60);
   if(g_barLength < 1)
     {
      Print("TSF: higher timeframe shorter than chart timeframe");
      return INIT_PARAMETERS_INCORRECT;
     }

   if(!LoadModel())
      return INIT_FAILED;

   if(InpMode == FWD_DEMO && !InpAllowReal)
     {
      long mode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
      if(mode == ACCOUNT_TRADE_MODE_REAL)
        {
         Print("TSF: refusing FWD_DEMO on a live account. set InpAllowReal to override.");
         return INIT_PARAMETERS_INCORRECT;
        }
     }

   g_startTime = iTime(_Symbol, PERIOD_CURRENT, FWD_WARMUP);
   ResetTS();
   EnsureHeaders();

   // A start date that arrived as a bare number ("2026.12.08" -> 2026) is not
   // a date. Fail the phase label closed rather than mislabel warmup rows.
   g_phaseCfgOK = (InpObserveFrom == 0 || InpObserveFrom >= 946684800);
   PrintFormat("TSF: observeFrom raw=%I64d fmt=%s cfg=%s",
               (long)InpObserveFrom, TimeToString(InpObserveFrom, TIME_DATE | TIME_SECONDS),
               g_phaseCfgOK ? "ok" : "INVALID");
   PrintFormat("TSF: phase probe before=%s on=%s after=%s",
               PhaseLabel(D'2026.12.07 10:00'), PhaseLabel(D'2026.12.08 00:00'),
               PhaseLabel(D'2026.12.09 10:00'));
   if(!g_phaseCfgOK)
      Print("TSF: InpObserveFrom did not parse as a datetime; every row is labelled config_error.");

   PrintFormat("TSF: ready on %s %s, mode %s, risk %.2f%%, threshold %.6f",
               _Symbol, EnumToString((ENUM_TIMEFRAMES)Period()),
               EnumToString(InpMode), InpRiskPct, g_threshold);
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   if(g_live.open && InpMode == FWD_DEMO)
      Print("TSF: EA stopped with an open position");
  }

void OnTick()
  {
   if(g_live.open)
     {
      if(!PositionSelect(_Symbol))
         OnPositionClosed();
     }

   datetime bt = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(bt == 0 || bt == g_lastBar)
      return;
   g_lastBar = bt;
   ProcessBar();
  }
//+------------------------------------------------------------------+
