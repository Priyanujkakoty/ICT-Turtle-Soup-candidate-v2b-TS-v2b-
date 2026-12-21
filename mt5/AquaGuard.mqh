//+------------------------------------------------------------------+
//|                                                    AquaGuard.mqh |
//|                                                                  |
//|  AquaGuard v1 - account-rule enforcement for AquaFunded 2-Step    |
//|  Pro, Phase 1.                                                   |
//|                                                                  |
//|  Deliberately independent of any strategy: this file knows nothing |
//|  about sweeps, models or thresholds. It knows account equity,     |
//|  open risk and two floors. Any EA can call AG_CanOpen() before it |
//|  sends an order, and AG_OrderOpen() wraps the send with the P2    |
//|  execution protections.                                           |
//|                                                                  |
//|  Every rule is evaluated against an AGSnapshot, never against the |
//|  live terminal directly. That is what makes the engine testable:  |
//|  the self-test builds synthetic snapshots and drives the exact    |
//|  same functions the live EA runs.                                 |
//+------------------------------------------------------------------+
#property copyright "ofx"
#property version   "1.00"

#include <Trade\Trade.mqh>

#define AG_MAX_POS      64
#define AG_MAX_ORD      64
#define AG_MAX_SYMBOLS  16
#define AG_STATE_VER    1

//--- block reasons, stored as text so a log stays readable
#define AG_OK            "ok"
#define AG_DAILY_DD      "daily_drawdown"
#define AG_TRAIL_DD      "trailing_drawdown"
#define AG_AGG_RISK      "aggregate_risk"
#define AG_DISCONNECTED  "disconnected"
#define AG_SPREAD        "spread"
#define AG_DUPLICATE     "duplicate"
#define AG_NO_STOP       "missing_stop"
#define AG_MANUAL        "manual_block"

//+------------------------------------------------------------------+
//| Account snapshot - the only input the engine sees                 |
//+------------------------------------------------------------------+
struct AGPosition
  {
   ulong             ticket;
   string            symbol;
   int               type;          // POSITION_TYPE_BUY / SELL
   double            volume;
   double            openPrice;
   double            sl;
   double            tp;
   double            profit;        // floating, includes commission+swap
  };

struct AGOrder
  {
   ulong             ticket;
   string            symbol;
   int               type;
   double            volume;
   double            price;
   double            sl;
  };

struct AGSnapshot
  {
   double            balance;
   double            equity;
   double            margin;
   bool              connected;
   datetime          gmtTime;
   int               nPos;
   int               nOrd;
   AGPosition        pos[AG_MAX_POS];
   AGOrder           ord[AG_MAX_ORD];
  };

//+------------------------------------------------------------------+
//| Configuration                                                     |
//+------------------------------------------------------------------+
struct AGConfig
  {
   double            dailyDDPct;        // 5.0
   double            maxDDPct;          // 10.0
   double            maxAggRiskPct;     // 0.50
   int               phase;             // 1, 2, 3 = funded
   double            startBalance;      // 0 = derive on first snapshot
   double            phase1TargetPct;   // 10.0
   double            phase2TargetPct;   // 5.0
   double            consistencyPct;    // 50.0 new accounts, 25.0 legacy
   double            qualifyDayPct;     // 0.50
   double            maxSpreadPips;     // 3.0
   double            maxSlipPips;       // 1.0
   bool              useSymbolLookup;   // false in tests
   double            pipValuePerLot;    // used when lookup is off
   double            noStopRiskPct;     // risk assumed for a stopless position
   int               magicFilter;       // 0 = every position counts
  };

//+------------------------------------------------------------------+
//| Persistent state                                                  |
//+------------------------------------------------------------------+
struct AGState
  {
   double            startBalance;
   double            hwm;               // max(balance, equity) ever seen
   double            dayAnchor;         // max(balance, equity) at 00:00 UTC
   datetime          dayAnchorDay;      // UTC midnight of that anchor
   double            dayStartEquity;
   bool              blocked;
   string            blockReason;
   datetime          blockTime;
   int               phase;
   double            bestDayProfit;
   double            totalProfit;
   double            dayProfit;
   datetime          dayProfitDay;
   int               qualifyingDays;
   int               version;
  };

//+------------------------------------------------------------------+
//| Derived limits                                                    |
//+------------------------------------------------------------------+
struct AGLimits
  {
   double            dailyFloor;
   double            trailingFloor;
   double            aggRisk;
   double            aggRiskPct;
   double            headroomDaily;
   double            headroomTrailing;
   double            targetMoney;
   double            phaseProgressPct;
   int               unprotected;
  };

//+------------------------------------------------------------------+
//| Helpers                                                           |
//+------------------------------------------------------------------+
datetime AG_MidnightUTC(const datetime t)
  {
   return (datetime)((long)t - (long)t % 86400);
  }

double AG_PipSize(const string symbol)
  {
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   int    dig   = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   if(point <= 0.0)
      return 0.0001;
   return (dig == 3 || dig == 5) ? point * 10.0 : point;
  }

// money risked if the stop is hit, per position
double AG_PositionRisk(const AGPosition &p, const AGConfig &cfg, const AGSnapshot &s)
  {
   if(p.sl <= 0.0)
      return s.equity * cfg.noStopRiskPct / 100.0;

   double tickSize  = cfg.useSymbolLookup ? SymbolInfoDouble(p.symbol, SYMBOL_TRADE_TICK_SIZE)  : 0.00001;
   double tickValue = cfg.useSymbolLookup ? SymbolInfoDouble(p.symbol, SYMBOL_TRADE_TICK_VALUE) : cfg.pipValuePerLot / 10.0;
   if(tickSize <= 0.0 || tickValue <= 0.0)
      return s.equity * cfg.noStopRiskPct / 100.0;

   double dist = MathAbs(p.openPrice - p.sl);
   return (dist / tickSize) * tickValue * p.volume;
  }

double AG_OrderRisk(const AGOrder &o, const AGConfig &cfg, const AGSnapshot &s)
  {
   if(o.sl <= 0.0)
      return s.equity * cfg.noStopRiskPct / 100.0;

   double tickSize  = cfg.useSymbolLookup ? SymbolInfoDouble(o.symbol, SYMBOL_TRADE_TICK_SIZE)  : 0.00001;
   double tickValue = cfg.useSymbolLookup ? SymbolInfoDouble(o.symbol, SYMBOL_TRADE_TICK_VALUE) : cfg.pipValuePerLot / 10.0;
   if(tickSize <= 0.0 || tickValue <= 0.0)
      return s.equity * cfg.noStopRiskPct / 100.0;

   double dist = MathAbs(o.price - o.sl);
   return (dist / tickSize) * tickValue * o.volume;
  }

//+------------------------------------------------------------------+
//| Aggregate open risk: positions plus pending orders                |
//+------------------------------------------------------------------+
double AG_AggregateRisk(const AGSnapshot &s, const AGConfig &cfg, int &unprotected)
  {
   double total = 0.0;
   unprotected  = 0;

   for(int i = 0; i < s.nPos; i++)
     {
      if(cfg.magicFilter != 0 && false)   // magic not carried in snapshot; filter upstream
         continue;
      if(s.pos[i].sl <= 0.0)
         unprotected++;
      total += AG_PositionRisk(s.pos[i], cfg, s);
     }

   for(int i = 0; i < s.nOrd; i++)
     {
      if(s.ord[i].sl <= 0.0)
         unprotected++;
      total += AG_OrderRisk(s.ord[i], cfg, s);
     }

   return total;
  }

//+------------------------------------------------------------------+
//| Roll the 00:00 UTC anchor                                          |
//|                                                                    |
//| The anchor is max(balance, equity) captured on the first evaluation |
//| after midnight UTC. It must not move during the day, or a losing    |
//| morning would lower the floor and buy the account room it should    |
//| not have.                                                          |
//+------------------------------------------------------------------+
void AG_RollDay(AGState &st, const AGSnapshot &s)
  {
   datetime today = AG_MidnightUTC(s.gmtTime);
   if(st.dayAnchorDay == 0)
     {
      st.dayAnchorDay    = today;
      st.dayAnchor       = MathMax(s.balance, s.equity);
      st.dayStartEquity  = s.equity;
      st.dayProfit       = 0.0;
      st.dayProfitDay    = today;
      return;
     }
   if(today == st.dayAnchorDay)
      return;

   // close the previous day's accounting before moving the anchor
   st.dayProfit = s.equity - st.dayStartEquity;
   if(st.dayProfit > st.bestDayProfit)
      st.bestDayProfit = st.dayProfit;
   if(st.startBalance > 0.0 && st.dayProfit >= st.startBalance * 0.005)
      st.qualifyingDays++;

   st.dayAnchorDay   = today;
   st.dayAnchor      = MathMax(s.balance, s.equity);
   st.dayStartEquity = s.equity;
   st.dayProfit      = 0.0;
   st.dayProfitDay   = today;
  }

//+------------------------------------------------------------------+
//| High-water mark - ratchets up, never down                          |
//+------------------------------------------------------------------+
void AG_UpdateHWM(AGState &st, const AGSnapshot &s)
  {
   double peak = MathMax(s.balance, s.equity);
   if(peak > st.hwm)
      st.hwm = peak;
  }

//+------------------------------------------------------------------+
//| Derive the two floors and the risk budget                          |
//+------------------------------------------------------------------+
void AG_ComputeLimits(const AGState &st, const AGSnapshot &s, const AGConfig &cfg,
                      AGLimits &L)
  {
   int unprotected = 0;
   L.dailyFloor      = st.dayAnchor * (1.0 - cfg.dailyDDPct / 100.0);
   L.trailingFloor   = st.hwm * (1.0 - cfg.maxDDPct / 100.0);
   L.aggRisk         = AG_AggregateRisk(s, cfg, unprotected);
   L.aggRiskPct      = (s.equity > 0.0) ? 100.0 * L.aggRisk / s.equity : 100.0;
   L.headroomDaily   = s.equity - L.dailyFloor;
   L.headroomTrailing= s.equity - L.trailingFloor;
   L.unprotected     = unprotected;

   double targetPct = (cfg.phase == 1) ? cfg.phase1TargetPct
                    : (cfg.phase == 2) ? cfg.phase2TargetPct : 0.0;
   L.targetMoney    = st.startBalance * targetPct / 100.0;
   L.phaseProgressPct = (L.targetMoney > 0.0)
                        ? 100.0 * (s.equity - st.startBalance) / L.targetMoney : 0.0;
  }

//+------------------------------------------------------------------+
//| Evaluate every hard rule and set the block flag                    |
//|                                                                    |
//| Order matters: a disconnected terminal cannot be trusted to report  |
//| equity, so it blocks first. Drawdown rules follow. Aggregate risk   |
//| is a soft block for NEW entries only - it never closes what is      |
//| already open.                                                      |
//+------------------------------------------------------------------+
bool AG_Evaluate(AGState &st, const AGSnapshot &s, const AGConfig &cfg,
                 AGLimits &L, string &reason)
  {
   AG_RollDay(st, s);
   AG_UpdateHWM(st, s);
   AG_ComputeLimits(st, s, cfg, L);

   if(!s.connected)
     {
      reason = AG_DISCONNECTED;
      st.blocked = true; st.blockReason = reason; st.blockTime = s.gmtTime;
      return false;
     }

   if(s.equity <= L.dailyFloor)
     {
      reason = AG_DAILY_DD;
      st.blocked = true; st.blockReason = reason; st.blockTime = s.gmtTime;
      return false;
     }

   if(s.equity <= L.trailingFloor)
     {
      reason = AG_TRAIL_DD;
      st.blocked = true; st.blockReason = reason; st.blockTime = s.gmtTime;
      return false;
     }

   reason = AG_OK;
   st.blocked = false;
   st.blockReason = "";
   return true;
  }

//+------------------------------------------------------------------+
//| May a new entry be sent?                                           |
//|                                                                    |
//| newRiskMoney is the money at risk on the candidate trade. The      |
//| aggregate cap is enforced here, before the order exists.           |
//+------------------------------------------------------------------+
bool AG_CanOpen(AGState &st, const AGSnapshot &s, const AGConfig &cfg,
                const double newRiskMoney, string &reason)
  {
   AGLimits L;
   if(!AG_Evaluate(st, s, cfg, L, reason))
      return false;

   if(L.aggRisk + newRiskMoney > s.equity * cfg.maxAggRiskPct / 100.0 + 1e-9)
     {
      reason = AG_AGG_RISK;
      return false;
     }
   return true;
  }

//+------------------------------------------------------------------+
//| P2 - execution protections                                         |
//+------------------------------------------------------------------+

// Terminal must be connected and the tick must be fresh.
bool AG_ConnectionOK(const string symbol, const int maxAgeSec, string &reason)
  {
   if(!TerminalInfoInteger(TERMINAL_CONNECTED))
     {
      reason = AG_DISCONNECTED;
      return false;
     }
   MqlTick t;
   if(!SymbolInfoTick(symbol, t) || t.bid <= 0.0 || t.ask <= 0.0)
     {
      reason = AG_DISCONNECTED;
      return false;
     }
   if(maxAgeSec > 0 && (TimeCurrent() - t.time) > maxAgeSec)
     {
      reason = "stale_tick";
      return false;
     }
   return true;
  }

// Spread must be inside the ceiling at the moment of submission, not at
// the moment the signal was computed.
bool AG_SpreadOK(const string symbol, const double maxSpreadPips, double &spreadPips,
                 string &reason)
  {
   MqlTick t;
   if(!SymbolInfoTick(symbol, t) || t.bid <= 0.0 || t.ask <= 0.0)
     {
      reason = AG_DISCONNECTED;
      return false;
     }
   double pip = AG_PipSize(symbol);
   spreadPips = (t.ask - t.bid) / pip;
   if(spreadPips > maxSpreadPips)
     {
      reason = AG_SPREAD;
      return false;
     }
   return true;
  }

// The pure decision, separated so the self-test can drive it without a
// live quote.
bool AG_SpreadPipsOK(const double spreadPips, const double maxSpreadPips,
                     string &reason)
  {
   if(spreadPips > maxSpreadPips)
     {
      reason = AG_SPREAD;
      return false;
     }
   return true;
  }

// A position with the same symbol, magic and tag means the previous send
// already landed - a restart must not double up.
bool AG_DuplicateExists(const string symbol, const long magic, const string tag)
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) != symbol)
         continue;
      if(magic != 0 && PositionGetInteger(POSITION_MAGIC) != magic)
         continue;
      if(tag != "" && StringFind(PositionGetString(POSITION_COMMENT), tag) < 0)
         continue;
      return true;
     }
   return false;
  }

//+------------------------------------------------------------------+
//| P2 - fill verification and the guarded send                       |
//+------------------------------------------------------------------+

// A fill is acceptable only inside the slippage tolerance, measured in pips
// from the price the decision was made on.
bool AG_FillOK(const double requested, const double filled, const string symbol,
               const double maxSlipPips, double &slipPips, string &reason)
  {
   double pip = AG_PipSize(symbol);
   if(pip <= 0.0)
     {
      reason = "bad_pip_size";
      return false;
     }
   slipPips = MathAbs(filled - requested) / pip;
   if(slipPips > maxSlipPips)
     {
      reason = "slippage";
      return false;
     }
   return true;
  }

struct AGOrderResult
  {
   bool              ok;
   string            reason;
   ulong             ticket;
   double            requested;
   double            filled;
   double            slipPips;
   double            volume;      // actually filled
   int               retcode;
   bool              partial;
  };

//+------------------------------------------------------------------+
//| Guarded send. Every P2 check runs here, in order, before the order |
//| leaves the terminal. The strategy calls this instead of            |
//| CTrade::Buy / CTrade::Sell.                                       |
//|                                                                    |
//| Returns false and fills res.reason on any refusal. A refusal is a  |
//| decision, not an error: the caller logs it and moves on.           |
//+------------------------------------------------------------------+
bool AG_OrderOpen(CTrade &trade, const string symbol, const int dir,
                  const double lots, const double sl, const double tp,
                  const string tag, const AGConfig &cfg,
                  AGState &st, AGOrderResult &res)
  {
   ZeroMemory(res);
   res.ok      = false;
   res.volume  = lots;
   res.retcode = -1;

   // 1. connection and a live tick
   string why = "";
   if(!AG_ConnectionOK(symbol, 120, why))
     {
      res.reason = why;
      return false;
     }

   // 2. spread at submission time, not at signal time
   MqlTick t;
   if(!SymbolInfoTick(symbol, t))
     {
      res.reason = AG_DISCONNECTED;
      return false;
     }
   double pip = AG_PipSize(symbol);
   double spreadPips = (t.ask - t.bid) / pip;
   if(!AG_SpreadPipsOK(spreadPips, cfg.maxSpreadPips, why))
     {
      res.reason = why;
      return false;
     }

   // 3. a restart must not double an entry that already landed
   if(tag != "" && AG_DuplicateExists(symbol, trade.RequestMagic(), tag))
     {
      res.reason = AG_DUPLICATE;
      return false;
     }

   // 4. account rules: floors first, then the aggregate risk budget
   AGSnapshot s;
   AG_TakeSnapshot(s, cfg.magicFilter);

   double refPrice = (dir == 1) ? t.ask : t.bid;
   double newRisk  = 0.0;
   if(sl > 0.0)
     {
      double tickSize  = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
      double tickValue = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE);
      if(tickSize > 0.0 && tickValue > 0.0)
         newRisk = (MathAbs(refPrice - sl) / tickSize) * tickValue * lots;
      else
         newRisk = s.equity * cfg.noStopRiskPct / 100.0;
     }
   else
     {
      res.reason = AG_NO_STOP;
      return false;
     }

   if(!AG_CanOpen(st, s, cfg, newRisk, why))
     {
      res.reason = why;
      return false;
     }

   // 5. send
   trade.SetExpertMagicNumber(trade.RequestMagic());
   bool sent = (dir == 1)
               ? trade.Buy(lots, symbol, 0.0, sl, tp, tag)
               : trade.Sell(lots, symbol, 0.0, sl, tp, tag);

   res.retcode = (int)trade.ResultRetcode();
   if(!sent)
     {
      // partial fills and rejects both land here; the retcode says which
      res.reason = (res.retcode == TRADE_RETCODE_DONE_PARTIAL) ? "partial"
                                                               : "rejected";
      return false;
     }

   // 6. verify what actually came back
   res.requested = refPrice;
   res.filled    = trade.ResultPrice();
   res.volume    = trade.ResultVolume();
   res.ticket    = trade.ResultOrder();
   res.partial   = (res.volume + 1e-9 < lots);

   if(res.partial)
     {
      res.reason = "partial";
      res.ok     = true;          // the trade exists; size is simply smaller
      return true;
     }

   if(!AG_FillOK(res.requested, res.filled, symbol, cfg.maxSlipPips,
                 res.slipPips, why))
     {
      res.reason = why;
      res.ok     = true;          // filled, but outside tolerance — caller decides
      return true;
     }

   res.ok     = true;
   res.reason = AG_OK;
   return true;
  }

//+------------------------------------------------------------------+
//| Build a live snapshot from the terminal                            |
//+------------------------------------------------------------------+
void AG_TakeSnapshot(AGSnapshot &s, const int magicFilter)
  {
   s.balance   = AccountInfoDouble(ACCOUNT_BALANCE);
   s.equity    = AccountInfoDouble(ACCOUNT_EQUITY);
   s.margin    = AccountInfoDouble(ACCOUNT_MARGIN);
   s.connected = (bool)TerminalInfoInteger(TERMINAL_CONNECTED);
   s.gmtTime   = TimeGMT();
   s.nPos      = 0;
   s.nOrd      = 0;

   for(int i = 0; i < PositionsTotal() && s.nPos < AG_MAX_POS; i++)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0)
         continue;
      if(magicFilter != 0 && PositionGetInteger(POSITION_MAGIC) != magicFilter)
         continue;
      int ip = s.nPos++;
      s.pos[ip].ticket    = tk;
      s.pos[ip].symbol    = PositionGetString(POSITION_SYMBOL);
      s.pos[ip].type      = (int)PositionGetInteger(POSITION_TYPE);
      s.pos[ip].volume    = PositionGetDouble(POSITION_VOLUME);
      s.pos[ip].openPrice = PositionGetDouble(POSITION_PRICE_OPEN);
      s.pos[ip].sl        = PositionGetDouble(POSITION_SL);
      s.pos[ip].tp        = PositionGetDouble(POSITION_TP);
      s.pos[ip].profit    = PositionGetDouble(POSITION_PROFIT)
                          + PositionGetDouble(POSITION_SWAP);
     }

   for(int i = 0; i < OrdersTotal() && s.nOrd < AG_MAX_ORD; i++)
     {
      ulong tk = OrderGetTicket(i);
      if(tk == 0)
         continue;
      if(magicFilter != 0 && OrderGetInteger(ORDER_MAGIC) != magicFilter)
         continue;
      int io = s.nOrd++;
      s.ord[io].ticket = tk;
      s.ord[io].symbol = OrderGetString(ORDER_SYMBOL);
      s.ord[io].type   = (int)OrderGetInteger(ORDER_TYPE);
      s.ord[io].volume = OrderGetDouble(ORDER_VOLUME_CURRENT);
      s.ord[io].price  = OrderGetDouble(ORDER_PRICE_OPEN);
      s.ord[io].sl     = OrderGetDouble(ORDER_SL);
     }
  }

//+------------------------------------------------------------------+
//| Persistence - key/value text file in the common folder             |
//+------------------------------------------------------------------+
bool AG_SaveState(const AGState &st, const string file)
  {
   int h = FileOpen(file, FILE_WRITE | FILE_TXT | FILE_COMMON | FILE_ANSI);
   if(h == INVALID_HANDLE)
      return false;
   FileWriteString(h, StringFormat("version=%d\r\n", st.version));
   FileWriteString(h, StringFormat("start_balance=%.2f\r\n", st.startBalance));
   FileWriteString(h, StringFormat("hwm=%.2f\r\n", st.hwm));
   FileWriteString(h, StringFormat("day_anchor=%.2f\r\n", st.dayAnchor));
   FileWriteString(h, StringFormat("day_anchor_day=%I64d\r\n", (long)st.dayAnchorDay));
   FileWriteString(h, StringFormat("day_start_equity=%.2f\r\n", st.dayStartEquity));
   FileWriteString(h, StringFormat("blocked=%d\r\n", st.blocked ? 1 : 0));
   FileWriteString(h, StringFormat("block_reason=%s\r\n", st.blockReason));
   FileWriteString(h, StringFormat("block_time=%I64d\r\n", (long)st.blockTime));
   FileWriteString(h, StringFormat("phase=%d\r\n", st.phase));
   FileWriteString(h, StringFormat("best_day_profit=%.2f\r\n", st.bestDayProfit));
   FileWriteString(h, StringFormat("total_profit=%.2f\r\n", st.totalProfit));
   FileWriteString(h, StringFormat("day_profit=%.2f\r\n", st.dayProfit));
   FileWriteString(h, StringFormat("day_profit_day=%I64d\r\n", (long)st.dayProfitDay));
   FileWriteString(h, StringFormat("qualifying_days=%d\r\n", st.qualifyingDays));
   FileClose(h);
   return true;
  }

bool AG_LoadState(AGState &st, const string file)
  {
   if(!FileIsExist(file, FILE_COMMON))
      return false;
   int h = FileOpen(file, FILE_READ | FILE_TXT | FILE_COMMON | FILE_ANSI);
   if(h == INVALID_HANDLE)
      return false;

   while(!FileIsEnding(h))
     {
      string line = FileReadString(h);
      if(line == "")
         continue;
      int eq = StringFind(line, "=");
      if(eq <= 0)
         continue;
      string k = StringSubstr(line, 0, eq);
      string v = StringSubstr(line, eq + 1);
      StringTrimLeft(v);
      StringTrimRight(v);

      if(k == "version")               st.version        = (int)StringToInteger(v);
      else if(k == "start_balance")    st.startBalance   = StringToDouble(v);
      else if(k == "hwm")              st.hwm            = StringToDouble(v);
      else if(k == "day_anchor")       st.dayAnchor      = StringToDouble(v);
      else if(k == "day_anchor_day")   st.dayAnchorDay   = (datetime)StringToInteger(v);
      else if(k == "day_start_equity") st.dayStartEquity = StringToDouble(v);
      else if(k == "blocked")          st.blocked        = (StringToInteger(v) != 0);
      else if(k == "block_reason")     st.blockReason    = v;
      else if(k == "block_time")       st.blockTime      = (datetime)StringToInteger(v);
      else if(k == "phase")            st.phase          = (int)StringToInteger(v);
      else if(k == "best_day_profit")  st.bestDayProfit  = StringToDouble(v);
      else if(k == "total_profit")     st.totalProfit    = StringToDouble(v);
      else if(k == "day_profit")       st.dayProfit      = StringToDouble(v);
      else if(k == "day_profit_day")   st.dayProfitDay   = (datetime)StringToInteger(v);
      else if(k == "qualifying_days")  st.qualifyingDays = (int)StringToInteger(v);
     }
   FileClose(h);
   return (st.version == AG_STATE_VER);
  }

//+------------------------------------------------------------------+
//| Shared block flag - readable by any EA on the terminal             |
//+------------------------------------------------------------------+
string AG_GlobalName()
  {
   return "AG_BLOCK_" + (string)AccountInfoInteger(ACCOUNT_LOGIN);
  }

void AG_PublishBlock(const bool blocked, const string reason)
  {
   GlobalVariableSet(AG_GlobalName(), blocked ? 1.0 : 0.0);
   GlobalVariableSet(AG_GlobalName() + "_T", (double)TimeCurrent());
   GlobalVariableSet(AG_GlobalName() + "_R", (double)StringGetCharacter(reason, 0));
  }

bool AG_GlobalBlocked()
  {
   return (GlobalVariableCheck(AG_GlobalName()) &&
           GlobalVariableGet(AG_GlobalName()) > 0.5);
  }
//+------------------------------------------------------------------+
