//+------------------------------------------------------------------+
//|                                            ICT_TurtleSoup.mq5    |
//|                                                                  |
//|  Exact MQL5 port of "ICT Turtle Soup | Flux Charts" (Pine v5).   |
//|                                                                  |
//|  Model    One evaluation per closed bar, on that bar's OHLC. The  |
//|           Pine script runs at bar close and reads the high/low   |
//|           of the same bar, so fills are simulated at Pine prices |
//|           and a same-bar TP/SL is possible. The MT5 tester runs  |
//|           "Open prices only": one tick per bar, no tick model.   |
//|                                                                  |
//|  Memory   O(1). One live TurtleSoup record, four rolling-window  |
//|           scans of <= max(mssOffset, barLength) bars, and three  |
//|           counters. No arrays, no history copies, no objects.    |
//|                                                                  |
//|  Output   One CSV row per simulated trade in the terminal common |
//|           folder, plus the Pine dashboard in the journal at end. |
//|                                                                  |
//|  Fidelity notes, all deliberate:                                 |
//|    - Entry uses lowMSS[1] / highMSS[1] under Breakout Method     |
//|      "Wick", the close under "Close", exactly as Pine.           |
//|    - TP is evaluated before SL on the same bar, but both ifs     |
//|      run; a bar that touches both records the STOP LOSS, the     |
//|      last write winning in Pine.                                 |
//|    - Dynamic take-profit exit price is the Pine min/max against  |
//|      the last-hour extreme, not a flat tpTarget fill.            |
//|    - A trade still open at the end of the test counts as a loss, |
//|      as the Pine dashboard does.                                 |
//|                                                                  |
//|  Stop    Default is the candle-anchored stop requested for this   |
//|           build: SL = signal candle low/high -/+ a 5 pip buffer, |
//|           so the distance is (entry to candle extreme) + 5 pips   |
//|           and varies trade to trade. The Pine source uses         |
//|           lowMSS/highMSS -/+ ATR * risk multiplier instead; set   |
//|           InpTpslMethod = Dynamic to get that behaviour back.     |
//+------------------------------------------------------------------+
#property copyright "ollie"
#property version   "1.00"
#property description "ICT Turtle Soup, bar-close simulation port of the Pine v5 indicator"

//--- Pine input options, same order and names
enum ENUM_TS_BREAKOUT
  {
   TS_BREAK_CLOSE = 0,   // Close
   TS_BREAK_WICK  = 1    // Wick
  };

enum ENUM_TS_ENTRY
  {
   TS_ENTRY_CLASSIC  = 0,  // Classic
   TS_ENTRY_ADAPTIVE = 1   // Adaptive
  };

enum ENUM_TS_TPSL
  {
   TS_TPSL_DYNAMIC = 0,  // Dynamic
   TS_TPSL_FIXED   = 1,  // Fixed %
   TS_TPSL_PIPS    = 2   // Fixed pips
  };

enum ENUM_TS_RISK
  {
   TS_RISK_HIGHEST = 0,  // Highest
   TS_RISK_HIGH    = 1,  // High
   TS_RISK_NORMAL  = 2,  // Normal
   TS_RISK_LOW     = 3,  // Low
   TS_RISK_LOWEST  = 4   // Lowest
  };

//--- session clock. The window is expressed in one of these zones and
//    converted to server time per bar, so the DST drift between New York,
//    London and the broker clock never shifts the window.
enum ENUM_TS_TZ
  {
   TS_TZ_SERVER  = 0,   // Server time
   TS_TZ_NEWYORK = 1,   // New York
   TS_TZ_LONDON  = 2    // London
  };

//--- internal state
enum ENUM_TS_DIR
  {
   TS_DIR_NONE  = 0,
   TS_DIR_LONG  = 1,
   TS_DIR_SHORT = -1
  };

enum ENUM_TS_STATE
  {
   TS_STATE_WAITING      = 0,  // Waiting For Liquidity Break
   TS_STATE_WAITING_EXEC = 1,  // Waiting For Execution
   TS_STATE_ENTRY_TAKEN  = 2,  // Entry Taken
   TS_STATE_DONE         = 3   // Done
  };

enum ENUM_TS_EXIT
  {
   TS_EXIT_NONE = 0,
   TS_EXIT_TP   = 1,
   TS_EXIT_SL   = 2
  };

enum ENUM_TS_SWEEP
  {
   TS_SWEEP_NONE     = 0,
   TS_SWEEP_BUYSIDE  = 1,
   TS_SWEEP_SELLSIDE = -1
  };

//--- Pine constant that is not an input
const int    TS_ATR_LEN      = 5;
const int    TS_ATR_WARMUP   = 1000;

input group "=== General Configuration ==="
input int              InpMssOffset       = 10;              // MSS Swing Length
input int              InpHigherTfMinutes = 60;              // Higher Timeframe (minutes)
input ENUM_TS_BREAKOUT InpBreakoutMethod  = TS_BREAK_WICK;   // Breakout Method
input ENUM_TS_ENTRY    InpEntryMethod     = TS_ENTRY_CLASSIC; // Entry Method

input group "=== TP / SL ==="
input ENUM_TS_TPSL InpTpslMethod    = TS_TPSL_PIPS;    // TP / SL Method
input ENUM_TS_RISK InpRiskAmount    = TS_RISK_LOW;     // Risk (Dynamic method)
input double       InpTpPercent     = 0.3;             // Take Profit %
input double       InpSlPercent     = 0.4;             // Stop Loss %
input double       InpRR            = 0.9;             // Risk:Reward Ratio
input double       InpRiskMultCustom = 0.0;            // Custom ATR mult (0 = use Risk dropdown)
input double       InpSlPips       = 5.0;              // Buffer beyond the signal candle (pips)
input bool         InpSlFromCandle = true;             // Anchor SL on the signal candle extreme
input bool         InpMaxTpLastHour = false;           // Take profit at last-hour liquidity

input group "=== Session filter ==="
input bool        InpUseSession   = false;         // Only take entries inside the session
input ENUM_TS_TZ  InpSessionTz    = TS_TZ_NEWYORK; // Session clock
input string      InpSessionStart = "09:30";       // Session start HH:MM
input string      InpSessionEnd   = "12:00";       // Session end HH:MM

input group "=== Research logging ==="
input bool   InpLogTrades = true;                       // Write the trade CSV
input string InpLogFile   = "turtle_soup_trades.csv";   // CSV name, common folder
input bool   InpVerbose   = false;                      // Per-bar state prints

//--- one live TurtleSoup, the Pine lastTS
struct TurtleSoup
  {
   bool          active;
   ENUM_TS_STATE state;
   datetime      startTime;
   datetime      lastHourTime;
   double        lastHourHigh;
   double        lastHourLow;

   ENUM_TS_SWEEP sweepSide;
   datetime      sweepStartTime;
   datetime      sweepEndTime;
   double        sweepPrice;

   ENUM_TS_DIR   entryDir;
   datetime      entryTime;
   double        entryPrice;
   double        entryAtr;
   double        slTarget;
   double        tpTarget;

   bool          hasExit;
   bool          accounted;
   datetime      exitTime;
   double        exitPrice;
   ENUM_TS_EXIT  exitReason;
  };

TurtleSoup g_ts;

int      g_barLength   = 0;
datetime g_lastBar     = 0;
datetime g_startTime   = 0;
bool     g_started     = false;
bool     g_logHeader   = false;

// Wilder ATR, Pine ta.atr(5). MT5's built-in iATR is a simple average of
// true range, not Wilder's recursive average, so it is computed here.
double   g_atr         = 0.0;
double   g_atrPrevClose = 0.0;
bool     g_atrReady    = false;

int      g_highBreaks  = 0;
int      g_lowBreaks   = 0;
int      g_wins        = 0;
int      g_losses      = 0;
double   g_totalPct    = 0.0;

//+------------------------------------------------------------------+
//| Helpers                                                          |
//+------------------------------------------------------------------+
double PipSize()
  {
   int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double point = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   if(digits == 3 || digits == 5)
      return point * 10.0;
   return point;
  }

double RiskMult()
  {
   if(InpRiskMultCustom > 0.0)
      return InpRiskMultCustom;
   switch(InpRiskAmount)
     {
      case TS_RISK_HIGHEST: return 10.0;
      case TS_RISK_HIGH:    return 6.5;
      case TS_RISK_NORMAL:  return 5.5;
      case TS_RISK_LOW:     return 3.5;
      case TS_RISK_LOWEST:  return 1.15;
     }
   return 6.5;
  }

double DiffPercent(double val1, double val2)
  {
   if(val2 == 0.0)
      return 0.0;
   return (MathAbs(val1 - val2) / val2) * 100.0;
  }

//--- session clock -------------------------------------------------
// The window is given in a real time zone and converted per bar, so a
// broker on Europe/Athens does not drift against New York twice a year.
// New York switches on the 2nd Sunday of March and the 1st Sunday of
// November; the EU switches on the last Sunday of March and October.

// Day of month of the n-th Sunday (n=1..5), 0 when the month has none.
int NthSunday(const int year, const int month, const int n)
  {
   MqlDateTime d;
   d.year = year;
   d.mon  = month;
   d.day  = 1;
   d.hour = 0;
   d.min  = 0;
   d.sec  = 0;
   datetime first = StructToTime(d);
   MqlDateTime f;
   TimeToStruct(first, f);
   int firstDow = f.day_of_week;              // 0 = Sunday
   int day = 1 + ((7 - firstDow) % 7) + (n - 1) * 7;
   int dim = DaysInMonth(year, month);
   return (day <= dim ? day : 0);
  }

int DaysInMonth(const int year, const int month)
  {
   static const int dim[12] = {31,28,31,30,31,30,31,31,30,31,30,31};
   if(month == 2 && ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0))
      return 29;
   return dim[month - 1];
  }

// Last Sunday of the month, 0 when the month has none.
int LastSunday(const int year, const int month)
  {
   int dim = DaysInMonth(year, month);
   MqlDateTime d;
   d.year = year;
   d.mon  = month;
   d.day  = dim;
   d.hour = 0;
   d.min  = 0;
   d.sec  = 0;
   MqlDateTime l;
   TimeToStruct(StructToTime(d), l);
   return dim - l.day_of_week;                // 0 = Sunday
  }

datetime At(const int year, const int month, const int day,
            const int hour, const int minute)
  {
   if(day <= 0)
      return 0;
   MqlDateTime d;
   d.year = year;
   d.mon  = month;
   d.day  = day;
   d.hour = hour;
   d.min  = minute;
   d.sec  = 0;
   return StructToTime(d);
  }

// Minutes east of UTC for New York and for the broker clock.
int NewYorkOffsetMinutes(const datetime serverTime)
  {
   MqlDateTime d;
   TimeToStruct(serverTime, d);
   int y = d.year;
   // Broker is Europe/Athens: +2 winter, +3 summer, last Sun Mar/Oct.
   datetime euStart = At(y, 3, LastSunday(y, 3), 3, 0);
   datetime euEnd   = At(y, 10, LastSunday(y, 10), 4, 0);
   int brokerOff = (serverTime >= euStart && serverTime < euEnd) ? 180 : 120;
   datetime utc = serverTime - brokerOff * 60;

   MqlDateTime u;
   TimeToStruct(utc, u);
   int uy = u.year;
   // US rule is stated in local time: 02:00 EST = 07:00 UTC,
   // 02:00 EDT = 06:00 UTC, 02:00 EST = 07:00 UTC on the way back.
   datetime usStart = At(uy, 3, NthSunday(uy, 3, 2), 7, 0);
   datetime usEnd   = At(uy, 11, NthSunday(uy, 11, 1), 6, 0);
   return (utc >= usStart && utc < usEnd) ? -240 : -300;
  }

// Minutes since midnight in the configured session clock.
int SessionMinutesOfDay(const datetime serverTime)
  {
   if(InpSessionTz == TS_TZ_SERVER)
     {
      MqlDateTime d;
      TimeToStruct(serverTime, d);
      return d.hour * 60 + d.min;
     }

   MqlDateTime d;
   TimeToStruct(serverTime, d);
   int y = d.year;
   datetime euStart = At(y, 3, LastSunday(y, 3), 3, 0);
   datetime euEnd   = At(y, 10, LastSunday(y, 10), 4, 0);
   int brokerOff = (serverTime >= euStart && serverTime < euEnd) ? 180 : 120;

   int zoneOff;
   if(InpSessionTz == TS_TZ_NEWYORK)
      zoneOff = NewYorkOffsetMinutes(serverTime);
   else
     {
      // London shares the EU switch dates with Athens.
      zoneOff = (serverTime >= euStart && serverTime < euEnd) ? 60 : 0;
     }

   datetime local = serverTime + (zoneOff - brokerOff) * 60;
   MqlDateTime l;
   TimeToStruct(local, l);
   return l.hour * 60 + l.min;
  }

// "HH:MM" -> minutes since midnight, -1 when malformed.
int ParseHhMm(const string s)
  {
   string parts[];
   if(StringSplit(s, ':', parts) != 2)
      return -1;
   int h = (int)StringToInteger(parts[0]);
   int m = (int)StringToInteger(parts[1]);
   if(h < 0 || h > 24 || m < 0 || m > 59 || (h == 24 && m != 0))
      return -1;
   return h * 60 + m;
  }

// True when the bar open time falls inside the configured window.
// End is exclusive; a window that wraps midnight is handled.
bool InSession(const datetime barTime)
  {
   if(!InpUseSession)
      return true;
   int start = ParseHhMm(InpSessionStart);
   int end   = ParseHhMm(InpSessionEnd);
   if(start < 0 || end < 0 || start == end)
      return true;
   int m = SessionMinutesOfDay(barTime);
   if(start < end)
      return (m >= start && m < end);
   return (m >= start || m < end);
  }

// Highest high of count bars starting at series index start.
// Returns -DBL_MAX when any bar is not loaded yet, so the caller
// skips the bar instead of trading on a half-built window.
double HighestHigh(const int start, const int count)
  {
   double hi = -DBL_MAX;
   for(int i = start; i < start + count; i++)
     {
      double v = iHigh(_Symbol, PERIOD_CURRENT, i);
      if(v <= 0.0)
         return -DBL_MAX;
      if(v > hi)
         hi = v;
     }
   return hi;
  }

double LowestLow(const int start, const int count)
  {
   double lo = DBL_MAX;
   for(int i = start; i < start + count; i++)
     {
      double v = iLow(_Symbol, PERIOD_CURRENT, i);
      if(v <= 0.0)
         return DBL_MAX;
      if(v < lo)
         lo = v;
     }
   return lo;
  }

double Atr()
  {
   if(!g_atrReady)
      return 0.0;
   return g_atr;
  }

// Pine ta.rma seed: SMA of the first ATR_LEN true ranges, then Wilder.
// The scan is bounded to ATR_WARMUP bars; 0.8^1000 is far below double
// resolution, so the seed has no measurable effect on the tested bars.
void WarmupAtr()
  {
   int total = iBars(_Symbol, PERIOD_CURRENT);
   if(total < TS_ATR_LEN + 3)
      return;

   int oldest = MathMax(2, total - TS_ATR_WARMUP);
   double sum = 0.0;
   int n = 0;
   double prevClose = 0.0;
   g_atr = 0.0;
   g_atrReady = false;

   for(int i = oldest; i >= 2; i--)
     {
      double h = iHigh(_Symbol, PERIOD_CURRENT, i);
      double l = iLow(_Symbol, PERIOD_CURRENT, i);
      double c = iClose(_Symbol, PERIOD_CURRENT, i);
      if(h <= 0.0 || l <= 0.0 || c <= 0.0)
         continue;

      double tr = h - l;
      if(prevClose > 0.0)
         tr = MathMax(tr, MathMax(MathAbs(h - prevClose), MathAbs(l - prevClose)));

      if(g_atr == 0.0)
        {
         sum += tr;
         n++;
         if(n == TS_ATR_LEN)
            g_atr = sum / TS_ATR_LEN;
        }
      else
         g_atr = (g_atr * (TS_ATR_LEN - 1) + tr) / TS_ATR_LEN;
      prevClose = c;
     }

   if(g_atr > 0.0 && prevClose > 0.0)
     {
      g_atrPrevClose = prevClose;
      g_atrReady = true;
     }
  }

void UpdateAtr()
  {
   if(!g_atrReady)
      return;
   double h = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double l = iLow(_Symbol, PERIOD_CURRENT, 1);
   double c = iClose(_Symbol, PERIOD_CURRENT, 1);
   if(h <= 0.0 || l <= 0.0 || c <= 0.0)
      return;
   double tr = h - l;
   if(g_atrPrevClose > 0.0)
      tr = MathMax(tr, MathMax(MathAbs(h - g_atrPrevClose), MathAbs(l - g_atrPrevClose)));
   g_atr = (g_atr * (TS_ATR_LEN - 1) + tr) / TS_ATR_LEN;
   g_atrPrevClose = c;
  }

void ResetTS()
  {
   g_ts.active         = false;
   g_ts.state          = TS_STATE_WAITING;
   g_ts.startTime      = 0;
   g_ts.lastHourTime   = 0;
   g_ts.lastHourHigh   = 0.0;
   g_ts.lastHourLow    = 0.0;
   g_ts.sweepSide      = TS_SWEEP_NONE;
   g_ts.sweepStartTime = 0;
   g_ts.sweepEndTime   = 0;
   g_ts.sweepPrice     = 0.0;
   g_ts.entryDir       = TS_DIR_NONE;
   g_ts.entryTime      = 0;
   g_ts.entryPrice     = 0.0;
   g_ts.entryAtr       = 0.0;
   g_ts.slTarget       = 0.0;
   g_ts.tpTarget       = 0.0;
   g_ts.hasExit        = false;
   g_ts.accounted      = false;
   g_ts.exitTime       = 0;
   g_ts.exitPrice      = 0.0;
   g_ts.exitReason     = TS_EXIT_NONE;
  }

string DirName(const ENUM_TS_DIR d)
  {
   if(d == TS_DIR_LONG)
      return "Long";
   if(d == TS_DIR_SHORT)
      return "Short";
   return "None";
  }

string SweepName(const ENUM_TS_SWEEP s)
  {
   if(s == TS_SWEEP_BUYSIDE)
      return "Buyside";
   if(s == TS_SWEEP_SELLSIDE)
      return "Sellside";
   return "None";
  }

//+------------------------------------------------------------------+
//| Entry, exactly the Pine price and target arithmetic              |
//+------------------------------------------------------------------+
void TakeEntry(const ENUM_TS_DIR dir, const double px,
               const double hiMSS, const double loMSS,
               const double atr, const datetime t)
  {
   if(px <= 0.0)
      return;

   g_ts.entryDir   = dir;
   g_ts.entryTime  = t;
   g_ts.entryPrice = px;
   g_ts.entryAtr   = atr;
   g_ts.state      = TS_STATE_ENTRY_TAKEN;

   if(InpTpslMethod == TS_TPSL_FIXED)
     {
      if(dir == TS_DIR_SHORT)
        {
         g_ts.slTarget = px * (1.0 + InpSlPercent / 100.0);
         g_ts.tpTarget = px * (1.0 - InpTpPercent / 100.0);
        }
      else
        {
         g_ts.slTarget = px * (1.0 - InpSlPercent / 100.0);
         g_ts.tpTarget = px * (1.0 + InpTpPercent / 100.0);
        }
     }
   else if(InpTpslMethod == TS_TPSL_PIPS)
     {
      double dist = InpSlPips * PipSize();
      // Signal candle is the bar being closed, series index 1.
      double sigHigh = iHigh(_Symbol, PERIOD_CURRENT, 1);
      double sigLow  = iLow(_Symbol, PERIOD_CURRENT, 1);
      if(dir == TS_DIR_SHORT)
        {
         g_ts.slTarget = (InpSlFromCandle ? sigHigh : px) + dist;
         g_ts.tpTarget = px - MathAbs(g_ts.slTarget - px) * InpRR;
        }
      else
        {
         g_ts.slTarget = (InpSlFromCandle ? sigLow : px) - dist;
         g_ts.tpTarget = px + MathAbs(px - g_ts.slTarget) * InpRR;
        }
     }
   else
     {
      double mult = RiskMult();
      if(dir == TS_DIR_SHORT)
        {
         g_ts.slTarget = hiMSS + atr * mult;
         g_ts.tpTarget = px - MathAbs(px - g_ts.slTarget) * InpRR;
        }
      else
        {
         g_ts.slTarget = loMSS - atr * mult;
         g_ts.tpTarget = px + MathAbs(px - g_ts.slTarget) * InpRR;
        }
     }

   if(InpVerbose)
      PrintFormat("TS %s entry %.5f sl %.5f tp %.5f atr %.5f sweep %s %s",
                  DirName(dir), px, g_ts.slTarget, g_ts.tpTarget, atr,
                  SweepName(g_ts.sweepSide),
                  TimeToString(t, TIME_DATE | TIME_MINUTES));
  }

//+------------------------------------------------------------------+
//| Exit registration. Pine writes TP first, then SL, so a bar that  |
//| touches both ends on the stop. Every call overwrites the record. |
//+------------------------------------------------------------------+
void RegisterExit(const ENUM_TS_EXIT reason, const double px, const datetime t)
  {
   g_ts.exitReason = reason;
   g_ts.exitPrice  = px;
   g_ts.exitTime   = t;
   g_ts.hasExit    = true;
   g_ts.state      = TS_STATE_DONE;

   if(reason == TS_EXIT_TP)
     {
      if(g_ts.entryDir == TS_DIR_LONG)
         g_highBreaks += 1;
      else
         g_lowBreaks += 1;
     }
   else
     {
      if(g_ts.entryDir == TS_DIR_LONG)
         g_highBreaks -= 1;
      else
         g_lowBreaks -= 1;
     }
  }

void CheckExit(const double h, const double l, const datetime t)
  {
   if(g_ts.entryPrice <= 0.0)
      return;

   if(InpTpslMethod == TS_TPSL_FIXED)
     {
      // Take profit
      if(g_ts.entryDir == TS_DIR_LONG &&
         ((h / g_ts.entryPrice) - 1.0) * 100.0 >= InpTpPercent)
         RegisterExit(TS_EXIT_TP, g_ts.entryPrice * (1.0 + InpTpPercent / 100.0), t);
      if(g_ts.entryDir == TS_DIR_SHORT &&
         ((l / g_ts.entryPrice) - 1.0) * 100.0 <= -InpTpPercent)
         RegisterExit(TS_EXIT_TP, g_ts.entryPrice * (1.0 - InpTpPercent / 100.0), t);

      // Stop loss, overwrites a same-bar take profit
      if(g_ts.entryDir == TS_DIR_LONG &&
         ((l / g_ts.entryPrice) - 1.0) * 100.0 <= -InpSlPercent)
         RegisterExit(TS_EXIT_SL, g_ts.entryPrice * (1.0 - InpSlPercent / 100.0), t);
      if(g_ts.entryDir == TS_DIR_SHORT &&
         ((h / g_ts.entryPrice) - 1.0) * 100.0 >= InpSlPercent)
         RegisterExit(TS_EXIT_SL, g_ts.entryPrice * (1.0 + InpSlPercent / 100.0), t);
      return;
     }

   // Take profit, dynamic
   if(g_ts.entryDir == TS_DIR_LONG &&
      ((InpMaxTpLastHour && h >= g_ts.lastHourHigh) || h >= g_ts.tpTarget))
     {
      double a = MathMax(g_ts.lastHourHigh, g_ts.tpTarget);
      double b = MathMin(g_ts.lastHourHigh, g_ts.tpTarget);
      RegisterExit(TS_EXIT_TP, (h >= a ? a : b), t);
     }
   if(g_ts.entryDir == TS_DIR_SHORT &&
      ((InpMaxTpLastHour && l <= g_ts.lastHourLow) || l <= g_ts.tpTarget))
     {
      double a = MathMin(g_ts.lastHourLow, g_ts.tpTarget);
      double b = MathMax(g_ts.lastHourLow, g_ts.tpTarget);
      RegisterExit(TS_EXIT_TP, (l <= a ? a : b), t);
     }

   // Stop loss, overwrites a same-bar take profit
   if(g_ts.entryDir == TS_DIR_LONG && l <= g_ts.slTarget)
      RegisterExit(TS_EXIT_SL, g_ts.slTarget, t);
   if(g_ts.entryDir == TS_DIR_SHORT && h >= g_ts.slTarget)
      RegisterExit(TS_EXIT_SL, g_ts.slTarget, t);
  }

//+------------------------------------------------------------------+
//| CSV row                                                          |
//+------------------------------------------------------------------+
void LogRow(const bool openTrade)
  {
   if(!InpLogTrades)
      return;

   int handle = FileOpen(InpLogFile,
                         FILE_WRITE | FILE_READ | FILE_CSV | FILE_ANSI | FILE_COMMON, ',');
   if(handle == INVALID_HANDLE)
      return;
   FileSeek(handle, 0, SEEK_END);
   if(!g_logHeader)
     {
      if(FileTell(handle) == 0)
         FileWrite(handle, "symbol", "timeframe", "ts_start", "entry_time", "exit_time",
                   "direction", "entry_price", "sl_price", "tp_price", "exit_price",
                   "exit_reason", "sweep_side", "sweep_time", "sweep_price",
                   "last_hour_high", "last_hour_low", "atr_at_entry",
                   "pips", "pct", "r_multiple");
      g_logHeader = true;
     }

   double sign = (g_ts.entryDir == TS_DIR_LONG ? 1.0 : -1.0);
   double pips = 0.0;
   double pct  = 0.0;
   double r    = 0.0;
   if(!openTrade && g_ts.exitPrice > 0.0)
     {
      pips = (g_ts.exitPrice - g_ts.entryPrice) * sign / PipSize();
      pct  = DiffPercent(g_ts.entryPrice, g_ts.exitPrice);
      double risk = MathAbs(g_ts.entryPrice - g_ts.slTarget);
      if(risk > 0.0)
         r = (g_ts.exitPrice - g_ts.entryPrice) * sign / risk;
     }

   FileWrite(handle, _Symbol,
             EnumToString((ENUM_TIMEFRAMES)Period()),
             TimeToString(g_ts.startTime, TIME_DATE | TIME_MINUTES),
             TimeToString(g_ts.entryTime, TIME_DATE | TIME_MINUTES),
             openTrade ? "" : TimeToString(g_ts.exitTime, TIME_DATE | TIME_MINUTES),
             DirName(g_ts.entryDir),
             DoubleToString(g_ts.entryPrice, _Digits),
             DoubleToString(g_ts.slTarget, _Digits),
             DoubleToString(g_ts.tpTarget, _Digits),
             openTrade ? "" : DoubleToString(g_ts.exitPrice, _Digits),
             openTrade ? "OPEN" : (g_ts.exitReason == TS_EXIT_TP ? "TP" : "SL"),
             SweepName(g_ts.sweepSide),
             TimeToString(g_ts.sweepEndTime, TIME_DATE | TIME_MINUTES),
             DoubleToString(g_ts.sweepPrice, _Digits),
             DoubleToString(g_ts.lastHourHigh, _Digits),
             DoubleToString(g_ts.lastHourLow, _Digits),
             DoubleToString(g_ts.entryAtr, _Digits),
             openTrade ? "" : DoubleToString(pips, 3),
             openTrade ? "" : DoubleToString(pct, 4),
             openTrade ? "" : DoubleToString(r, 4));
   FileClose(handle);
  }

//+------------------------------------------------------------------+
//| Account one closed trade, exactly the Pine dashboard formula     |
//+------------------------------------------------------------------+
void AccountExit()
  {
   if(g_ts.accounted || !g_ts.hasExit)
      return;
   g_ts.accounted = true;

   bool success = ((g_ts.entryDir == TS_DIR_LONG  && g_ts.exitPrice > g_ts.entryPrice) ||
                   (g_ts.entryDir == TS_DIR_SHORT && g_ts.exitPrice < g_ts.entryPrice));
   double pct = MathAbs(DiffPercent(g_ts.entryPrice, g_ts.exitPrice));
   if(success)
     {
      g_wins++;
      g_totalPct += pct;
     }
   else
     {
      g_losses++;
      g_totalPct -= pct;
     }

   LogRow(false);
  }

//+------------------------------------------------------------------+
//| One closed bar, the whole Pine bar body in order                 |
//+------------------------------------------------------------------+
void ProcessClosedBar()
  {
   const int bar = 1;
   datetime t = iTime(_Symbol, PERIOD_CURRENT, bar);
   if(t == 0 || t < g_startTime)
      return;

   if(!g_atrReady)
     {
      WarmupAtr();
      if(!g_atrReady)
         return;
     }
   UpdateAtr();

   double hi12  = HighestHigh(bar, g_barLength);
   double lo12  = LowestLow(bar, g_barLength);
   double hiMSS = HighestHigh(bar, InpMssOffset);
   double loMSS = LowestLow(bar, InpMssOffset);
   double hiMSS1 = HighestHigh(bar + 1, InpMssOffset);
   double loMSS1 = LowestLow(bar + 1, InpMssOffset);
   double atr = Atr();
   if(hi12 == -DBL_MAX || lo12 == DBL_MAX ||
      hiMSS == -DBL_MAX || loMSS == DBL_MAX ||
      hiMSS1 == -DBL_MAX || loMSS1 == DBL_MAX || atr <= 0.0)
      return;

   double h = iHigh(_Symbol, PERIOD_CURRENT, bar);
   double l = iLow(_Symbol, PERIOD_CURRENT, bar);
   double c = iClose(_Symbol, PERIOD_CURRENT, bar);
   if(c <= 0.0 || h <= 0.0 || l <= 0.0 || h < l)
      return;

   // 1. New Turtle Soup only when the last one has an exit price
   bool createNew = true;
   if(g_ts.active && !g_ts.hasExit)
      createNew = false;
   if(createNew)
     {
      ResetTS();
      g_ts.active       = true;
      g_ts.state        = TS_STATE_WAITING;
      g_ts.startTime    = t;
      g_ts.lastHourTime = iTime(_Symbol, PERIOD_CURRENT, bar + g_barLength);
      g_ts.lastHourHigh = hi12;
      g_ts.lastHourLow  = lo12;
      if(InpVerbose)
         PrintFormat("TS new soup at %s hi %.5f lo %.5f",
                     TimeToString(t, TIME_DATE | TIME_MINUTES), hi12, lo12);
     }

   // 2. Liquidity sweep, then MSS execution
   if(g_ts.active)
     {
      if(g_ts.state == TS_STATE_WAITING && t > g_ts.startTime)
        {
         double brkLow  = (InpBreakoutMethod == TS_BREAK_CLOSE ? c : l);
         double brkHigh = (InpBreakoutMethod == TS_BREAK_CLOSE ? c : h);

         if(brkLow < g_ts.lastHourLow)
           {
            g_ts.sweepSide      = TS_SWEEP_SELLSIDE;
            g_ts.sweepStartTime = g_ts.lastHourTime;
            g_ts.sweepEndTime   = t;
            g_ts.sweepPrice     = g_ts.lastHourLow;
            if(InpEntryMethod == TS_ENTRY_CLASSIC || g_highBreaks > g_lowBreaks)
               g_ts.entryDir = TS_DIR_LONG;
            else
               g_ts.entryDir = TS_DIR_SHORT;
            g_ts.state = TS_STATE_WAITING_EXEC;
            if(InpVerbose)
               PrintFormat("TS sellside grab %s dir %s",
                           TimeToString(t, TIME_DATE | TIME_MINUTES),
                           DirName(g_ts.entryDir));
           }
         else if(brkHigh > g_ts.lastHourHigh)
           {
            g_ts.sweepSide      = TS_SWEEP_BUYSIDE;
            g_ts.sweepStartTime = g_ts.lastHourTime;
            g_ts.sweepEndTime   = t;
            g_ts.sweepPrice     = g_ts.lastHourHigh;
            if(InpEntryMethod == TS_ENTRY_CLASSIC || g_highBreaks <= g_lowBreaks)
               g_ts.entryDir = TS_DIR_SHORT;
            else
               g_ts.entryDir = TS_DIR_LONG;
            g_ts.state = TS_STATE_WAITING_EXEC;
            if(InpVerbose)
               PrintFormat("TS buyside grab %s dir %s",
                           TimeToString(t, TIME_DATE | TIME_MINUTES),
                           DirName(g_ts.entryDir));
           }
        }

      if(g_ts.state == TS_STATE_WAITING_EXEC && t > g_ts.sweepEndTime && InSession(t))
        {
         if(g_ts.entryDir == TS_DIR_SHORT)
           {
            double trig = (InpBreakoutMethod == TS_BREAK_CLOSE ? c : l);
            if(trig < loMSS1)
              {
               double px = (InpBreakoutMethod == TS_BREAK_CLOSE ? c : loMSS1);
               TakeEntry(TS_DIR_SHORT, px, hiMSS, loMSS, atr, t);
              }
           }
         else if(g_ts.entryDir == TS_DIR_LONG)
           {
            double trig = (InpBreakoutMethod == TS_BREAK_CLOSE ? c : h);
            if(trig > hiMSS1)
              {
               double px = (InpBreakoutMethod == TS_BREAK_CLOSE ? c : hiMSS1);
               TakeEntry(TS_DIR_LONG, px, hiMSS, loMSS, atr, t);
              }
           }
        }
     }

   // 3. Exit check on the same bar the entry can land
   if(g_ts.active && g_ts.state == TS_STATE_ENTRY_TAKEN)
      CheckExit(h, l, t);

   // 4. Render stage turns Take Profit / Stop Loss into Done
   if(g_ts.hasExit)
      AccountExit();
  }

//+------------------------------------------------------------------+
//| Init                                                             |
//+------------------------------------------------------------------+
int OnInit()
  {
   int tfSec = PeriodSeconds(PERIOD_CURRENT);
   if(tfSec <= 0)
     {
      Print("TS: chart timeframe unavailable");
      return INIT_PARAMETERS_INCORRECT;
     }
   int tfMin = tfSec / 60;
   if(tfMin <= 0 || InpHigherTfMinutes <= tfMin || InpHigherTfMinutes % tfMin != 0)
     {
      PrintFormat("TS: higher timeframe %d min must be a multiple above the chart timeframe %d min",
                  InpHigherTfMinutes, tfMin);
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpMssOffset < 1 || InpRR <= 0.0)
     {
      Print("TS: MSS Swing Length must be >= 1 and R:R must be > 0");
      return INIT_PARAMETERS_INCORRECT;
     }

   g_barLength = InpHigherTfMinutes / tfMin;

   ResetTS();

   PrintFormat("ICT_TurtleSoup ready. %s %s mss=%d htf=%dm bars=%d breakout=%s entry=%s tpsl=%s risk=%s rr=%.2f atr=%d",
               _Symbol, EnumToString((ENUM_TIMEFRAMES)Period()), InpMssOffset,
               InpHigherTfMinutes, g_barLength,
               EnumToString(InpBreakoutMethod), EnumToString(InpEntryMethod),
               EnumToString(InpTpslMethod), EnumToString(InpRiskAmount),
               InpRR, TS_ATR_LEN);
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
//| Deinit: close out the dashboard and any trade still open          |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   if(g_ts.active && g_ts.state == TS_STATE_ENTRY_TAKEN && !g_ts.hasExit)
     {
      // Pine counts a still-open trade as a loss
      g_losses++;
      LogRow(true);
     }

   int total = g_wins + g_losses;
   double winrate = (total > 0 ? 100.0 * g_wins / total : 0.0);
   double avg = (total > 0 ? g_totalPct / total : 0.0);
   PrintFormat("TS dashboard: entries=%d wins=%d losses=%d winrate=%.2f%% avg=%.4f%% total=%.4f%% highBreaks=%d lowBreaks=%d",
               total, g_wins, g_losses, winrate, avg, g_totalPct,
               g_highBreaks, g_lowBreaks);
  }

//+------------------------------------------------------------------+
//| Tick: one evaluation per closed bar                              |
//+------------------------------------------------------------------+
void OnTick()
  {
   datetime bt = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(bt == 0)
      return;
   if(!g_started)
     {
      g_started = true;
      g_startTime = bt;
      return;
     }
   if(bt == g_lastBar)
      return;
   g_lastBar = bt;
   ProcessClosedBar();
  }
//+------------------------------------------------------------------+
