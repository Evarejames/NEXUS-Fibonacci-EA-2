//+------------------------------------------------------------------+
//| NEXUS Fibonacci EA v1.0                                          |
//| Multi-symbol Fibonacci retracement Expert Advisor for MT5        |
//| Strategy: confirmed market structure + 0.50-0.618 retracement    |
//|          + closed-candle engulfing/rejection confirmation        |
//| Risk: fixed fractional sizing, daily loss limits, one position   |
//+------------------------------------------------------------------+
#property strict
#property version   "1.03"
#property description "NEXUS Fibonacci EA v1.0 - automatic multi-symbol MT5 EA"

#include <Trade/Trade.mqh>
#include <NEXUS\NEXUS_CandidateLogger.mqh>

CTrade trade;
CNexusCandidateLogger g_candidateLogger;

//---------------------------- Inputs --------------------------------
input string          InpSymbolsCSV          = "XAUUSD,EURUSD";
input ENUM_TIMEFRAMES InpTimeframe           = PERIOD_M15;
input long            InpMagicNumber         = 7122026;
input bool            InpEnableTrading       = false; // OFF by default; enable in Strategy Tester to simulate orders

input double          InpRiskPercent          = 1.0;
input int             InpMaxOpenPositions     = 5;       // Maximum simultaneous EA positions across symbols
input int             InpMaxDailyLosingTrades = 2;
input double          InpMaxDailyLossPercent  = 3.0;

input int             InpLookbackBars         = 250;
input int             InpSwingLeftBars        = 3;       // Older bars
input int             InpSwingRightBars       = 3;       // Newer bars
input int             InpATRPeriod            = 14;
input double          InpATRStopBuffer        = 0.20;

input double          InpFibZoneShallow       = 0.500;
input double          InpFibZoneDeep          = 0.618;
input double          InpFibExtension         = 1.618;
input double          InpMinimumRR            = 2.0;
input int             InpMinimumSignalScore    = 70; // 0-100; confluence score gate

input bool            InpUseEngulfing         = true;
input bool            InpUseRejection         = true;
input double          InpWickBodyRatio        = 1.5;

input int             InpMaxSpreadPoints      = 50;
input int             InpTimerSeconds         = 5;
input int             InpDeviationPoints      = 20;

input bool            InpUseBreakEven         = false;
input double          InpBreakEvenAtR         = 1.0;
input bool            InpUseTrailingStop       = false;
input double          InpTrailingATRMultiple  = 1.5;

//---------------------------- Globals -------------------------------
string   g_symbols[];
datetime g_lastBarTime[];
string   g_status = "Initialising";
int      g_dailyLossCount = 0;
double   g_dailyClosedPnL = 0.0;
double   g_dailyFloatingPnL = 0.0;
double   g_dayStartEquity = 0.0;
datetime g_dayStart = 0;

//---------------------------- Utilities -----------------------------
string TrimString(string value)
{
   StringTrimLeft(value);
   StringTrimRight(value);
   return value;
}

string UpperString(string value)
{
   StringToUpper(value);
   return value;
}

string ResolveBrokerSymbol(string requested)
{
   requested = TrimString(requested);
   if(requested == "")
      return "";

   if(SymbolSelect(requested, true))
      return requested;

   string wanted = UpperString(requested);
   int total = SymbolsTotal(false);

   // Prefer symbols whose broker name contains the requested base name.
   for(int i = 0; i < total; i++)
   {
      string candidate = SymbolName(i, false);
      string upperCandidate = UpperString(candidate);

      if(StringFind(upperCandidate, wanted) >= 0)
      {
         if(SymbolSelect(candidate, true))
            return candidate;
      }
   }
   return "";
}

double NormalizePriceToTick(string symbol, double price)
{
   double tickSize = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
   int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);

   if(tickSize <= 0.0)
      return NormalizeDouble(price, digits);

   return NormalizeDouble(MathRound(price / tickSize) * tickSize, digits);
}

int VolumeDigitsFromStep(double step)
{
   for(int d = 0; d <= 8; d++)
   {
      if(MathAbs(step - NormalizeDouble(step, d)) < 0.00000001)
         return d;
   }
   return 2;
}

double NormalizeVolumeDown(string symbol, double volume)
{
   double minVol = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
   double maxVol = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX);
   double step   = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);

   if(step <= 0.0 || minVol <= 0.0)
      return 0.0;

   if(volume < minVol)
      return 0.0; // Do not force minimum volume and exceed risk.

   volume = MathMin(volume, maxVol);
   volume = MathFloor(volume / step + 1e-9) * step;

   if(volume < minVol)
      return 0.0;

   return NormalizeDouble(volume, VolumeDigitsFromStep(step));
}

bool GetTick(string symbol, MqlTick &tick)
{
   return SymbolInfoTick(symbol, tick);
}

bool HasOpenEAPosition()
{
   int count = 0;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;

      if((long)PositionGetInteger(POSITION_MAGIC) == InpMagicNumber)
         count++;
   }
   return (count >= InpMaxOpenPositions);
}

bool HasPositionOnSymbol(string symbol)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;

      if(PositionGetString(POSITION_SYMBOL) == symbol &&
         (long)PositionGetInteger(POSITION_MAGIC) == InpMagicNumber)
         return true;
   }
   return false;
}

datetime GetServerDayStart()
{
   MqlDateTime dt;
   TimeToStruct(TimeTradeServer(), dt);
   dt.hour = 0;
   dt.min = 0;
   dt.sec = 0;
   return StructToTime(dt);
}

string DailyEquityKey(datetime dayStart)
{
   return "NEXUS_DAY_EQ_" + IntegerToString((int)InpMagicNumber) + "_" +
          TimeToString(dayStart, TIME_DATE);
}

string PositionRiskKey(long positionId)
{
   return "NEXUS_INITIAL_RISK_" + IntegerToString((int)InpMagicNumber) + "_" +
          IntegerToString(positionId);
}

void UpdateDailyStatistics()
{
   datetime currentDayStart = GetServerDayStart();
   if(g_dayStart != currentDayStart)
   {
      g_dayStart = currentDayStart;
      string equityKey = DailyEquityKey(g_dayStart);
      if(GlobalVariableCheck(equityKey))
         g_dayStartEquity = GlobalVariableGet(equityKey);
      else
      {
         // First EA observation of this server day. If the EA was offline at
         // midnight, MT5 cannot reconstruct exact midnight equity here.
         g_dayStartEquity = AccountInfoDouble(ACCOUNT_EQUITY);
         GlobalVariableSet(equityKey, g_dayStartEquity);
      }
   }

   g_dailyLossCount = 0;
   g_dailyClosedPnL = 0.0;
   g_dailyFloatingPnL = 0.0;

   for(int p = PositionsTotal() - 1; p >= 0; p--)
   {
      ulong ticket = PositionGetTicket(p);
      if(ticket == 0) continue;
      if((long)PositionGetInteger(POSITION_MAGIC) != InpMagicNumber) continue;
      g_dailyFloatingPnL += PositionGetDouble(POSITION_PROFIT)
                          + PositionGetDouble(POSITION_SWAP);
   }

   if(!HistorySelect(g_dayStart, TimeTradeServer()))
      return;

   long positionIds[];
   double positionNet[];
   int count = 0;
   int total = HistoryDealsTotal();

   for(int i = 0; i < total; i++)
   {
      ulong deal = HistoryDealGetTicket(i);
      if(deal == 0 ||
         (long)HistoryDealGetInteger(deal, DEAL_MAGIC) != InpMagicNumber)
         continue;

      ENUM_DEAL_ENTRY entry = (ENUM_DEAL_ENTRY)HistoryDealGetInteger(deal, DEAL_ENTRY);
      if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY)
         continue;

      double net = HistoryDealGetDouble(deal, DEAL_PROFIT)
                 + HistoryDealGetDouble(deal, DEAL_SWAP)
                 + HistoryDealGetDouble(deal, DEAL_COMMISSION);
      g_dailyClosedPnL += net;

      long positionId = (long)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
      int slot = -1;
      for(int j = 0; j < count; j++)
      {
         if(positionIds[j] == positionId) { slot = j; break; }
      }
      if(slot < 0)
      {
         slot = count++;
         ArrayResize(positionIds, count);
         ArrayResize(positionNet, count);
         positionIds[slot] = positionId;
         positionNet[slot] = 0.0;
      }
      positionNet[slot] += net;
   }

   for(int k = 0; k < count; k++)
      if(positionNet[k] < 0.0)
         g_dailyLossCount++;
}

bool DailyRiskBlocked()
{
   UpdateDailyStatistics();

   if(g_dailyLossCount >= InpMaxDailyLosingTrades)
   {
      g_status = "Blocked: daily losing-trade limit";
      return true;
   }

   double referenceEquity = (g_dayStartEquity > 0.0)
                            ? g_dayStartEquity
                            : AccountInfoDouble(ACCOUNT_EQUITY);
   double maxLossMoney = referenceEquity * InpMaxDailyLossPercent / 100.0;

   if(g_dailyClosedPnL + g_dailyFloatingPnL <= -maxLossMoney)
   {
      g_status = "Blocked: daily EA loss limit (closed + floating)";
      return true;
   }
   return false;
}

double CalculateATR(MqlRates &rates[], int count, int period)
{
   if(count < period + 2)
      return 0.0;

   double sum = 0.0;
   for(int i = 1; i <= period; i++)
   {
      double highLow = rates[i].high - rates[i].low;
      double highPrevClose = MathAbs(rates[i].high - rates[i+1].close);
      double lowPrevClose = MathAbs(rates[i].low - rates[i+1].close);
      double tr = MathMax(highLow, MathMax(highPrevClose, lowPrevClose));
      sum += tr;
   }
   return sum / period;
}

// Finds the two most recent confirmed pivots.
// idx1/value1 = newest pivot; idx2/value2 = previous pivot.
// rates[] must be a series array (index 0 is current bar).
bool FindLastTwoPivots(MqlRates &rates[], int count, bool findHigh,
                       int &idx1, int &idx2, double &value1, double &value2)
{
   idx1 = -1;
   idx2 = -1;
   value1 = 0.0;
   value2 = 0.0;

   int oldestCandidate = count - InpSwingLeftBars - 1;
   int newestCandidate = InpSwingRightBars + 1;

   for(int i = newestCandidate; i <= oldestCandidate; i++)
   {
      bool pivot = true;
      double candidate = findHigh ? rates[i].high : rates[i].low;

      for(int j = 1; j <= InpSwingLeftBars; j++)
      {
         if(findHigh && candidate <= rates[i+j].high) pivot = false;
         if(!findHigh && candidate >= rates[i+j].low) pivot = false;
      }

      for(int j = 1; j <= InpSwingRightBars; j++)
      {
         if(findHigh && candidate <= rates[i-j].high) pivot = false;
         if(!findHigh && candidate >= rates[i-j].low) pivot = false;
      }

      if(!pivot)
         continue;

      if(idx1 < 0)
      {
         idx1 = i;
         value1 = candidate;
      }
      else
      {
         idx2 = i;
         value2 = candidate;
         return true;
      }
   }
   return false;
}

// Find the closest confirmed pivot of requested type that is older
// (larger series index) than anchorIndex.
bool FindPivotOlderThan(MqlRates &rates[], int count, bool findHigh,
                        int anchorIndex, int &foundIndex, double &foundValue)
{
   foundIndex = -1;
   foundValue = 0.0;

   int oldestCandidate = count - InpSwingLeftBars - 1;
   int newestCandidate = MathMax(InpSwingRightBars + 1, anchorIndex + 1);

   for(int i = newestCandidate; i <= oldestCandidate; i++)
   {
      bool pivot = true;
      double candidate = findHigh ? rates[i].high : rates[i].low;

      for(int j = 1; j <= InpSwingLeftBars; j++)
      {
         if(findHigh && candidate <= rates[i+j].high) pivot = false;
         if(!findHigh && candidate >= rates[i+j].low) pivot = false;
      }

      for(int j = 1; j <= InpSwingRightBars; j++)
      {
         if(findHigh && candidate <= rates[i-j].high) pivot = false;
         if(!findHigh && candidate >= rates[i-j].low) pivot = false;
      }

      if(pivot)
      {
         foundIndex = i;
         foundValue = candidate;
         return true;
      }
   }
   return false;
}

bool BullishEngulfing(MqlRates &rates[])
{
   bool previousBear = rates[2].close < rates[2].open;
   bool currentBull  = rates[1].close > rates[1].open;

   double prevTop = MathMax(rates[2].open, rates[2].close);
   double prevBottom = MathMin(rates[2].open, rates[2].close);
   double currTop = MathMax(rates[1].open, rates[1].close);
   double currBottom = MathMin(rates[1].open, rates[1].close);

   return previousBear && currentBull &&
          currTop >= prevTop && currBottom <= prevBottom;
}

bool BearishEngulfing(MqlRates &rates[])
{
   bool previousBull = rates[2].close > rates[2].open;
   bool currentBear  = rates[1].close < rates[1].open;

   double prevTop = MathMax(rates[2].open, rates[2].close);
   double prevBottom = MathMin(rates[2].open, rates[2].close);
   double currTop = MathMax(rates[1].open, rates[1].close);
   double currBottom = MathMin(rates[1].open, rates[1].close);

   return previousBull && currentBear &&
          currTop >= prevTop && currBottom <= prevBottom;
}

bool BullishRejection(MqlRates &rates[])
{
   double body = MathAbs(rates[1].close - rates[1].open);
   double lowerWick = MathMin(rates[1].open, rates[1].close) - rates[1].low;
   double range = rates[1].high - rates[1].low;

   if(body <= 0.0 || range <= 0.0)
      return false;

   return rates[1].close > rates[1].open &&
          lowerWick >= body * InpWickBodyRatio &&
          rates[1].close >= rates[1].low + range * 0.60;
}

bool BearishRejection(MqlRates &rates[])
{
   double body = MathAbs(rates[1].close - rates[1].open);
   double upperWick = rates[1].high - MathMax(rates[1].open, rates[1].close);
   double range = rates[1].high - rates[1].low;

   if(body <= 0.0 || range <= 0.0)
      return false;

   return rates[1].close < rates[1].open &&
          upperWick >= body * InpWickBodyRatio &&
          rates[1].close <= rates[1].low + range * 0.40;
}

double CalculateRiskVolume(string symbol, ENUM_ORDER_TYPE orderType,
                           double entry, double stopLoss)
{
   double riskMoney = AccountInfoDouble(ACCOUNT_EQUITY) * InpRiskPercent / 100.0;
   double oneLotProfit = 0.0;

   if(!OrderCalcProfit(orderType, symbol, 1.0, entry, stopLoss, oneLotProfit))
   {
      Print("OrderCalcProfit failed for ", symbol, ". Error: ", GetLastError());
      return 0.0;
   }

   double oneLotLoss = MathAbs(oneLotProfit);
   if(oneLotLoss <= 0.0)
      return 0.0;

   double rawVolume = riskMoney / oneLotLoss;
   return NormalizeVolumeDown(symbol, rawVolume);
}

bool SpreadIsAcceptable(string symbol, MqlTick &tick)
{
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   if(point <= 0.0)
      return false;

   double spreadPoints = (tick.ask - tick.bid) / point;
   if(spreadPoints > InpMaxSpreadPoints)
   {
      g_status = symbol + ": spread filter";
      return false;
   }
   return true;
}

bool StopsAreValid(string symbol, double entry, double sl, double tp)
{
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   long stopLevel = SymbolInfoInteger(symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double minimumDistance = (double)stopLevel * point;

   if(minimumDistance > 0.0)
   {
      if(MathAbs(entry - sl) < minimumDistance ||
         MathAbs(tp - entry) < minimumDistance)
         return false;
   }
   return true;
}

void ManageOpenPositions()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;

      if((long)PositionGetInteger(POSITION_MAGIC) != InpMagicNumber)
         continue;

      string symbol = PositionGetString(POSITION_SYMBOL);
      ENUM_POSITION_TYPE type = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
      double openPrice = PositionGetDouble(POSITION_PRICE_OPEN);
      double currentSL = PositionGetDouble(POSITION_SL);
      double currentTP = PositionGetDouble(POSITION_TP);
      long positionId = (long)PositionGetInteger(POSITION_IDENTIFIER);
      string riskKey = PositionRiskKey(positionId);

      MqlTick tick;
      if(!GetTick(symbol, tick))
         continue;

      double initialRisk = 0.0;
      if(GlobalVariableCheck(riskKey))
         initialRisk = GlobalVariableGet(riskKey);
      else if(currentSL > 0.0)
      {
         // Backward-compatible recovery for positions opened before this build.
         initialRisk = MathAbs(openPrice - currentSL);
         if(initialRisk > 0.0)
            GlobalVariableSet(riskKey, initialRisk);
      }
      if(initialRisk <= 0.0)
         continue;

      double currentPrice = (type == POSITION_TYPE_BUY) ? tick.bid : tick.ask;
      double profitDistance = (type == POSITION_TYPE_BUY)
                              ? currentPrice - openPrice
                              : openPrice - currentPrice;

      if(InpUseBreakEven && profitDistance >= initialRisk * InpBreakEvenAtR)
      {
         double newSL = NormalizePriceToTick(symbol, openPrice);
         bool improve = (type == POSITION_TYPE_BUY)
                        ? (currentSL < newSL || currentSL == 0.0)
                        : (currentSL > newSL || currentSL == 0.0);

         if(improve)
         {
            if(!trade.PositionModify(ticket, newSL, currentTP) ||
               trade.ResultRetcode() != TRADE_RETCODE_DONE)
               Print("NEXUS: break-even modification failed for ticket ", ticket,
                     " retcode=", trade.ResultRetcode(), " ",
                     trade.ResultRetcodeDescription());
            else
               currentSL = newSL;
         }
      }

      if(InpUseTrailingStop)
      {
         MqlRates rates[];
         ArraySetAsSeries(rates, true);
         if(CopyRates(symbol, InpTimeframe, 0, InpATRPeriod + 5, rates) < InpATRPeriod + 3)
            continue;

         double atr = CalculateATR(rates, ArraySize(rates), InpATRPeriod);
         if(atr <= 0.0)
            continue;

         double trailDistance = atr * InpTrailingATRMultiple;
         double newSL = (type == POSITION_TYPE_BUY)
                        ? currentPrice - trailDistance
                        : currentPrice + trailDistance;
         newSL = NormalizePriceToTick(symbol, newSL);

         bool improve = (type == POSITION_TYPE_BUY)
                        ? (newSL > currentSL && newSL < currentPrice)
                        : ((currentSL == 0.0 || newSL < currentSL) && newSL > currentPrice);

         if(improve)
         {
            if(!trade.PositionModify(ticket, newSL, currentTP) ||
               trade.ResultRetcode() != TRADE_RETCODE_DONE)
               Print("NEXUS: trailing-stop modification failed for ticket ", ticket,
                     " retcode=", trade.ResultRetcode(), " ",
                     trade.ResultRetcodeDescription());
         }
      }
   }
}

//------------------------- Chart visuals ----------------------------
string ChartObjectPrefix()
{
   return "NEXUS_FIB_" + _Symbol + "_";
}

void DrawHorizontalLevel(string name, double price, color lineColor,
                         ENUM_LINE_STYLE style, int width, string label)
{
   if(_Symbol == "")
      return;

   if(ObjectFind(0, name) < 0)
      ObjectCreate(0, name, OBJ_HLINE, 0, 0, price);

   ObjectSetDouble(0, name, OBJPROP_PRICE, price);
   ObjectSetInteger(0, name, OBJPROP_COLOR, lineColor);
   ObjectSetInteger(0, name, OBJPROP_STYLE, style);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetString(0, name, OBJPROP_TOOLTIP,
                   label + " | " + DoubleToString(price, _Digits));
}

void DrawPriceText(string name, datetime when, double price,
                   string caption, color textColor, int fontSize)
{
   if(ObjectFind(0, name) < 0)
      ObjectCreate(0, name, OBJ_TEXT, 0, when, price);

   ObjectMove(0, name, 0, when, price);
   ObjectSetString(0, name, OBJPROP_TEXT, caption);
   ObjectSetString(0, name, OBJPROP_FONT, "Arial");
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, fontSize);
   ObjectSetInteger(0, name, OBJPROP_COLOR, textColor);
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, ANCHOR_LEFT);
   ObjectSetInteger(0, name, OBJPROP_BACK, false);
}

void DrawSwingMarker(string name, datetime when, double price,
                     bool isHigh, string caption)
{
   if(ObjectFind(0, name) < 0)
      ObjectCreate(0, name, OBJ_ARROW, 0, when, price);

   ObjectMove(0, name, 0, when, price);
   ObjectSetInteger(0, name, OBJPROP_ARROWCODE, isHigh ? 234 : 233);
   ObjectSetInteger(0, name, OBJPROP_COLOR, isHigh ? clrTomato : clrLimeGreen);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 2);
   DrawPriceText(name + "_TXT", when, price, caption,
                 isHigh ? clrTomato : clrLimeGreen, 8);
}

void DrawFibonacciAnalysis(string symbol, MqlRates &rates[],
                           bool bullish, int anchorIndex, int impulseEndIndex,
                           double swingLow, double swingHigh,
                           double zoneLow, double zoneHigh,
                           double atr, string analysisStatus)
{
   if(symbol != _Symbol)
      return; // Avoid plotting one instrument's prices on another chart.

   string prefix = ChartObjectPrefix();
   double range = swingHigh - swingLow;
   if(range <= 0.0 || anchorIndex < 0 || impulseEndIndex < 0)
      return;

   double fib50 = bullish
                  ? swingHigh - range * InpFibZoneShallow
                  : swingLow + range * InpFibZoneShallow;
   double fib618 = bullish
                   ? swingHigh - range * InpFibZoneDeep
                   : swingLow + range * InpFibZoneDeep;
   double extension = bullish
                      ? swingLow + range * InpFibExtension
                      : swingHigh - range * InpFibExtension;

   datetime zoneStart = rates[impulseEndIndex].time;
   datetime zoneEnd = TimeCurrent() + (datetime)(PeriodSeconds(InpTimeframe) * 30);

   string zoneName = prefix + "RETRACEMENT_ZONE";
   if(ObjectFind(0, zoneName) < 0)
      ObjectCreate(0, zoneName, OBJ_RECTANGLE, 0,
                   zoneStart, zoneHigh, zoneEnd, zoneLow);

   ObjectMove(0, zoneName, 0, zoneStart, zoneHigh);
   ObjectMove(0, zoneName, 1, zoneEnd, zoneLow);
   ObjectSetInteger(0, zoneName, OBJPROP_COLOR,
                    (long)ColorToARGB(bullish ? clrSeaGreen : clrIndianRed, 45));
   ObjectSetInteger(0, zoneName, OBJPROP_FILL, true);
   ObjectSetInteger(0, zoneName, OBJPROP_BACK, true);
   ObjectSetInteger(0, zoneName, OBJPROP_STYLE, STYLE_SOLID);
   ObjectSetInteger(0, zoneName, OBJPROP_WIDTH, 1);
   ObjectSetString(0, zoneName, OBJPROP_TOOLTIP,
                   "NEXUS 0.500-0.618 Fibonacci retracement zone");

   DrawHorizontalLevel(prefix + "FIB_50", fib50, clrDodgerBlue,
                       STYLE_DASH, 1, "Fib 0.500");
   DrawHorizontalLevel(prefix + "FIB_618", fib618, clrDeepSkyBlue,
                       STYLE_DASH, 1, "Fib 0.618");
   DrawHorizontalLevel(prefix + "SWING_LOW", swingLow, clrSilver,
                       STYLE_DOT, 1, "Impulse swing low");
   DrawHorizontalLevel(prefix + "SWING_HIGH", swingHigh, clrSilver,
                       STYLE_DOT, 1, "Impulse swing high");
   DrawHorizontalLevel(prefix + "EXTENSION", extension, clrGold,
                       STYLE_DASHDOT, 2, "Fib 1.618 extension");

   DrawSwingMarker(prefix + "ANCHOR",
                   rates[anchorIndex].time,
                   bullish ? swingLow : swingHigh,
                   !bullish,
                   bullish ? "IMPULSE LOW" : "IMPULSE HIGH");

   DrawSwingMarker(prefix + "IMPULSE_END",
                   rates[impulseEndIndex].time,
                   bullish ? swingHigh : swingLow,
                   bullish,
                   bullish ? "IMPULSE HIGH" : "IMPULSE LOW");

   datetime labelTime = TimeCurrent() + (datetime)(PeriodSeconds(InpTimeframe) * 2);
   DrawPriceText(prefix + "ZONE_LABEL", labelTime,
                 (zoneLow + zoneHigh) / 2.0,
                 bullish ? "BUY ZONE 0.50-0.618" : "SELL ZONE 0.50-0.618",
                 bullish ? clrLimeGreen : clrTomato, 9);

   string panelText =
      "NEXUS FIBONACCI EA v1.02" +
      "\nSymbol: " + symbol +
      "\nStructure: " + (bullish ? "BULLISH (HH/HL)" : "BEARISH (LH/LL)") +
      "\nSwing low: " + DoubleToString(swingLow, _Digits) +
      "\nSwing high: " + DoubleToString(swingHigh, _Digits) +
      "\nFib 0.500: " + DoubleToString(fib50, _Digits) +
      "\nFib 0.618: " + DoubleToString(fib618, _Digits) +
      "\nRetracement zone: " + DoubleToString(zoneLow, _Digits) +
      " - " + DoubleToString(zoneHigh, _Digits) +
      "\n1.618 extension: " + DoubleToString(extension, _Digits) +
      "\nATR: " + DoubleToString(atr, _Digits) +
      "\nAnalysis: " + analysisStatus;

   string panelName = prefix + "ANALYSIS_PANEL";
   if(ObjectFind(0, panelName) < 0)
      ObjectCreate(0, panelName, OBJ_LABEL, 0, 0, 0);

   ObjectSetInteger(0, panelName, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, panelName, OBJPROP_XDISTANCE, 12);
   ObjectSetInteger(0, panelName, OBJPROP_YDISTANCE, 18);
   ObjectSetInteger(0, panelName, OBJPROP_COLOR, clrWhite);
   ObjectSetInteger(0, panelName, OBJPROP_FONTSIZE, 9);
   ObjectSetString(0, panelName, OBJPROP_FONT, "Consolas");
   ObjectSetString(0, panelName, OBJPROP_TEXT, panelText);
   ObjectSetInteger(0, panelName, OBJPROP_BACK, false);
   ChartRedraw(0);
}

void DrawTradeLevels(string symbol, bool isBuy, double entry,
                     double sl, double tp)
{
   if(symbol != _Symbol)
      return;

   string prefix = ChartObjectPrefix();
   color entryColor = clrDodgerBlue;
   color stopColor = clrTomato;
   color targetColor = clrLimeGreen;

   DrawHorizontalLevel(prefix + "TRADE_ENTRY", entry, entryColor,
                       STYLE_SOLID, 2, "NEXUS ENTRY");
   DrawHorizontalLevel(prefix + "TRADE_SL", sl, stopColor,
                       STYLE_SOLID, 2, "NEXUS STOP LOSS");
   DrawHorizontalLevel(prefix + "TRADE_TP", tp, targetColor,
                       STYLE_SOLID, 2, "NEXUS TAKE PROFIT");

   datetime markerTime = iTime(symbol, InpTimeframe, 1);
   string arrowName = prefix + "TRADE_SIGNAL";
   if(ObjectFind(0, arrowName) < 0)
      ObjectCreate(0, arrowName, OBJ_ARROW, 0, markerTime, entry);

   ObjectMove(0, arrowName, 0, markerTime, entry);
   ObjectSetInteger(0, arrowName, OBJPROP_ARROWCODE, isBuy ? 233 : 234);
   ObjectSetInteger(0, arrowName, OBJPROP_COLOR,
                    isBuy ? clrLimeGreen : clrTomato);
   ObjectSetInteger(0, arrowName, OBJPROP_WIDTH, 3);
   ChartRedraw(0);
}

bool DetectBullishFVG(MqlRates &rates[])
{
   return (rates[1].low > rates[3].high);
}

bool DetectBearishFVG(MqlRates &rates[])
{
   return (rates[1].high < rates[3].low);
}

void DrawTimedLabel(string symbol, string tag, datetime when, double price,
                    string caption, color clr)
{
   if(symbol != _Symbol) return;
   string name = ChartObjectPrefix() + tag + "_" + IntegerToString((long)when);
   if(ObjectFind(0, name) < 0)
      ObjectCreate(0, name, OBJ_TEXT, 0, when, price);
   ObjectMove(0, name, 0, when, price);
   ObjectSetString(0, name, OBJPROP_TEXT, caption);
   ObjectSetString(0, name, OBJPROP_FONT, "Arial");
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 8);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_BACK, false);
}

void DrawTimedZone(string symbol, string tag, datetime fromTime,
                   datetime toTime, double top, double bottom, color clr,
                   string tooltip)
{
   if(symbol != _Symbol || top <= bottom) return;
   string name = ChartObjectPrefix() + tag + "_" + IntegerToString((long)fromTime);
   if(ObjectFind(0, name) < 0)
      ObjectCreate(0, name, OBJ_RECTANGLE, 0, fromTime, top, toTime, bottom);
   ObjectMove(0, name, 0, fromTime, top);
   ObjectMove(0, name, 1, toTime, bottom);
   ObjectSetInteger(0, name, OBJPROP_COLOR, (long)ColorToARGB(clr, 45));
   ObjectSetInteger(0, name, OBJPROP_FILL, true);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, tooltip);
}

void DrawHistoricalSignal(string symbol, bool isBuy, MqlRates &signalBar,
                          int score, double entry, double sl, double tp)
{
   if(symbol != _Symbol) return;
   string prefix = ChartObjectPrefix() + "HIST_" +
                  IntegerToString((long)signalBar.time);
   string arrow = prefix + (isBuy ? "_BUY" : "_SELL");
   if(ObjectFind(0, arrow) < 0)
      ObjectCreate(0, arrow, OBJ_ARROW, 0, signalBar.time,
                   isBuy ? signalBar.low : signalBar.high);
   ObjectMove(0, arrow, 0, signalBar.time,
              isBuy ? signalBar.low : signalBar.high);
   ObjectSetInteger(0, arrow, OBJPROP_ARROWCODE, isBuy ? 233 : 234);
   ObjectSetInteger(0, arrow, OBJPROP_COLOR, isBuy ? clrLimeGreen : clrTomato);
   ObjectSetInteger(0, arrow, OBJPROP_WIDTH, 2);
   DrawTimedLabel(symbol, "SCORE", signalBar.time,
                  isBuy ? signalBar.low : signalBar.high,
                  IntegerToString(score) + "/100", clrWhite);

   datetime endTime = signalBar.time + (datetime)(PeriodSeconds(InpTimeframe) * 12);
   DrawTimedZone(symbol, "RR_RISK", signalBar.time, endTime,
                 MathMax(entry, sl), MathMin(entry, sl), clrIndianRed,
                 "Historical trade risk area");
   DrawTimedZone(symbol, "RR_REWARD", signalBar.time, endTime,
                 MathMax(entry, tp), MathMin(entry, tp), clrSeaGreen,
                 "Historical trade reward area");
}

void DrawMarketStructure(string symbol, MqlRates &rates[],
                         double lastHigh, double lastLow,
                         int highPivotIndex, int lowPivotIndex,
                         bool bullishStructure, bool bearishStructure,
                         double atr)
{
   if(symbol != _Symbol || atr <= 0.0) return;
   datetime nowBar = rates[1].time;
   datetime future = TimeCurrent() + (datetime)(PeriodSeconds(InpTimeframe) * 25);
   double zoneHalf = atr * 0.12;

   // Confirmed swing levels become support/resistance zones.
   datetime resistanceTime = (highPivotIndex >= 0) ? rates[highPivotIndex].time : rates[1].time;
   datetime supportTime = (lowPivotIndex >= 0) ? rates[lowPivotIndex].time : rates[1].time;
   DrawTimedZone(symbol, "RESISTANCE", resistanceTime, future,
                 lastHigh + zoneHalf, lastHigh - zoneHalf, clrIndianRed,
                 "Automatic resistance zone from confirmed swing high");
   DrawTimedZone(symbol, "SUPPORT", supportTime, future,
                 lastLow + zoneHalf, lastLow - zoneHalf, clrDodgerBlue,
                 "Automatic support zone from confirmed swing low");

   bool bullBOS = rates[1].close > lastHigh;
   bool bearBOS = rates[1].close < lastLow;
   bool bullCHOCH = bearishStructure && bullBOS;
   bool bearCHOCH = bullishStructure && bearBOS;
   bool bullSweep = rates[1].low < lastLow && rates[1].close > lastLow;
   bool bearSweep = rates[1].high > lastHigh && rates[1].close < lastHigh;

   if(bullCHOCH)
      DrawTimedLabel(symbol, "CHOCH_BULL", nowBar, rates[1].low,
                     "CHOCH bullish", clrLimeGreen);
   else if(bearCHOCH)
      DrawTimedLabel(symbol, "CHOCH_BEAR", nowBar, rates[1].high,
                     "CHOCH bearish", clrTomato);
   else if(bullBOS)
      DrawTimedLabel(symbol, "BOS_BULL", nowBar, rates[1].low,
                     "BOS bullish", clrLimeGreen);
   else if(bearBOS)
      DrawTimedLabel(symbol, "BOS_BEAR", nowBar, rates[1].high,
                     "BOS bearish", clrTomato);

   if(bullSweep)
      DrawTimedLabel(symbol, "SWEEP_BULL", nowBar, rates[1].low,
                     "Liquidity sweep", clrAqua);
   if(bearSweep)
      DrawTimedLabel(symbol, "SWEEP_BEAR", nowBar, rates[1].high,
                     "Liquidity sweep", clrOrange);

   if(DetectBullishFVG(rates))
      DrawTimedZone(symbol, "FVG_BULL", rates[3].time, future,
                    rates[1].low, rates[3].high, clrMediumSeaGreen,
                    "Bullish fair value gap (three-candle imbalance)");
   if(DetectBearishFVG(rates))
      DrawTimedZone(symbol, "FVG_BEAR", rates[3].time, future,
                    rates[3].low, rates[1].high, clrSalmon,
                    "Bearish fair value gap (three-candle imbalance)");
}

int CalculateSignalScore(bool fibZone, bool candleConfirm,
                         bool bos, bool sweep, bool fvg, bool srConfluence)
{
   int score = 0;
   if(fibZone)       score += 25;
   if(candleConfirm) score += 20;
   score += 20; // Directional confirmed HH/HL or LH/LL structure is mandatory.
   if(bos)           score += 10;
   if(sweep)         score += 10;
   if(fvg)           score += 10;
   if(srConfluence)  score += 5;
   return MathMin(100, score);
}

string BuildScoreReasons(bool bos, bool sweep, bool fvg, bool srConfluence)
{
   string reasons = "Base: Fib zone + structure + candle";
   if(bos) reasons += " | BOS";
   if(sweep) reasons += " | liquidity sweep";
   if(fvg) reasons += " | FVG";
   if(srConfluence) reasons += " | S/R confluence";
   if(!bos) reasons += " | no BOS";
   if(!sweep) reasons += " | no sweep";
   if(!fvg) reasons += " | no FVG";
   if(!srConfluence) reasons += " | no S/R confluence";
   return reasons;
}

bool PlaceTrade(string symbol, bool isBuy, double swingLow, double swingHigh,
                double atr)
{
   MqlTick tick;
   if(!GetTick(symbol, tick))
      return false;

   if(!SpreadIsAcceptable(symbol, tick))
      return false;

   double entry = isBuy ? tick.ask : tick.bid;
   double impulseRange = swingHigh - swingLow;
   if(impulseRange <= 0.0)
      return false;

   double buffer = atr * InpATRStopBuffer;
   double sl = isBuy ? swingLow - buffer : swingHigh + buffer;

   // Use the farther of the Fibonacci extension or the minimum-R target.
   double fibTarget = isBuy
                      ? swingLow + impulseRange * InpFibExtension
                      : swingHigh - impulseRange * InpFibExtension;

   double riskDistance = MathAbs(entry - sl);
   double rrTarget = isBuy
                     ? entry + riskDistance * InpMinimumRR
                     : entry - riskDistance * InpMinimumRR;

   double tp = isBuy ? MathMax(fibTarget, rrTarget)
                     : MathMin(fibTarget, rrTarget);

   sl = NormalizePriceToTick(symbol, sl);
   tp = NormalizePriceToTick(symbol, tp);

   if((isBuy && (sl >= entry || tp <= entry)) ||
      (!isBuy && (sl <= entry || tp >= entry)))
   {
      g_status = symbol + ": invalid trade geometry";
      return false;
   }

   if(!StopsAreValid(symbol, entry, sl, tp))
   {
      g_status = symbol + ": broker stop-distance filter";
      return false;
   }

   double actualRR = MathAbs(tp - entry) / MathAbs(entry - sl);
   if(actualRR + 1e-6 < InpMinimumRR)
   {
      g_status = symbol + ": RR filter";
      return false;
   }

   double volume = CalculateRiskVolume(symbol,
                                       isBuy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL,
                                       entry, sl);
   if(volume <= 0.0)
   {
      g_status = symbol + ": calculated volume below broker minimum";
      return false;
   }

   trade.SetExpertMagicNumber(InpMagicNumber);
   trade.SetDeviationInPoints(InpDeviationPoints);
   trade.SetTypeFillingBySymbol(symbol);

   string comment = isBuy ? "NEXUS Fib BUY" : "NEXUS Fib SELL";
   bool result = isBuy
                 ? trade.Buy(volume, symbol, 0.0, sl, tp, comment)
                 : trade.Sell(volume, symbol, 0.0, sl, tp, comment);

   if(result && (trade.ResultRetcode() == TRADE_RETCODE_DONE ||
                 trade.ResultRetcode() == TRADE_RETCODE_DONE_PARTIAL ||
                 trade.ResultRetcode() == TRADE_RETCODE_PLACED))
   {
      double filledEntry = trade.ResultPrice();
      if(filledEntry <= 0.0)
         filledEntry = entry;

      ulong dealTicket = trade.ResultDeal();
      if(dealTicket > 0 && HistoryDealSelect(dealTicket))
      {
         long positionId = (long)HistoryDealGetInteger(dealTicket, DEAL_POSITION_ID);
         if(positionId > 0)
            GlobalVariableSet(PositionRiskKey(positionId), MathAbs(filledEntry - sl));
      }

      DrawTradeLevels(symbol, isBuy, filledEntry, sl, tp);

      g_status = symbol + (isBuy ? ": BUY placed" : ": SELL placed");
      Print(g_status, " volume=", volume, " entry=", filledEntry,
            " SL=", sl, " TP=", tp,
            " RR=", DoubleToString(actualRR, 2));
      return true;
   }

   g_status = symbol + ": order rejected, retcode=" +
              IntegerToString((int)trade.ResultRetcode());
   Print(g_status, " ", trade.ResultRetcodeDescription());
   return false;
}

void ProcessSymbol(string symbol)
{
   MqlRates rates[];
   ArraySetAsSeries(rates, true);

   int requestedBars = MathMax(InpLookbackBars, 100);
   int copied = CopyRates(symbol, InpTimeframe, 0, requestedBars, rates);

   int minimumBars = InpATRPeriod + InpSwingLeftBars +
                     InpSwingRightBars + 20;

   if(copied < minimumBars)
   {
      g_status = symbol + ": insufficient history";
      return;
   }

   // Only evaluate once per newly completed bar.
   datetime currentBarTime = rates[0].time;
   int symbolIndex = -1;

   for(int i = 0; i < ArraySize(g_symbols); i++)
   {
      if(g_symbols[i] == symbol)
      {
         symbolIndex = i;
         break;
      }
   }

   if(symbolIndex < 0)
      return;

   if(g_lastBarTime[symbolIndex] == currentBarTime)
      return;

   g_lastBarTime[symbolIndex] = currentBarTime;

   if(DailyRiskBlocked())
      return;
   if(HasOpenEAPosition())
   {
      g_status = "Waiting: maximum EA position count reached";
      return;
   }
   if(HasPositionOnSymbol(symbol))
   {
      g_status = symbol + ": EA position already open on this symbol";
      return;
   }

   int highIdx1, highIdx2, lowIdx1, lowIdx2;
   double high1, high2, low1, low2;

   if(!FindLastTwoPivots(rates, copied, true,
                         highIdx1, highIdx2, high1, high2))
   {
      g_status = symbol + ": waiting for swing highs";
      return;
   }

   if(!FindLastTwoPivots(rates, copied, false,
                         lowIdx1, lowIdx2, low1, low2))
   {
      g_status = symbol + ": waiting for swing lows";
      return;
   }

   bool bullishStructure = (high1 > high2 && low1 > low2);
   bool bearishStructure = (high1 < high2 && low1 < low2);

   if(!bullishStructure && !bearishStructure)
   {
      g_status = symbol + ": no directional structure";
      return;
   }

   double swingLow = 0.0;
   double swingHigh = 0.0;
   int anchorIndex = -1;
   int otherIndex = -1;
   double otherValue = 0.0;

   if(bullishStructure)
   {
      // Latest confirmed high must have an older confirmed low before it.
      if(!FindPivotOlderThan(rates, copied, false, highIdx1,
                             anchorIndex, swingLow))
      {
         g_status = symbol + ": no bullish impulse anchor";
         return;
      }
      swingHigh = high1;
   }
   else
   {
      // Latest confirmed low must have an older confirmed high before it.
      if(!FindPivotOlderThan(rates, copied, true, lowIdx1,
                             anchorIndex, swingHigh))
      {
         g_status = symbol + ": no bearish impulse anchor";
         return;
      }
      swingLow = low1;
   }

   double impulseRange = swingHigh - swingLow;
   if(impulseRange <= 0.0)
      return;

   double zoneShallow, zoneDeep;
   if(bullishStructure)
   {
      zoneShallow = swingHigh - impulseRange * InpFibZoneShallow;
      zoneDeep    = swingHigh - impulseRange * InpFibZoneDeep;
   }
   else
   {
      zoneShallow = swingLow + impulseRange * InpFibZoneShallow;
      zoneDeep    = swingLow + impulseRange * InpFibZoneDeep;
   }

   double zoneLow = MathMin(zoneShallow, zoneDeep);
   double zoneHigh = MathMax(zoneShallow, zoneDeep);

   double analysisATR = CalculateATR(rates, copied, InpATRPeriod);
   DrawMarketStructure(symbol, rates, high1, low1, highIdx1, lowIdx1,
                       bullishStructure, bearishStructure, analysisATR);
   string structureStatus = bullishStructure
                            ? "Bullish structure; monitoring retracement"
                            : "Bearish structure; monitoring retracement";

   DrawFibonacciAnalysis(symbol, rates, bullishStructure,
                         anchorIndex,
                         bullishStructure ? highIdx1 : lowIdx1,
                         swingLow, swingHigh,
                         zoneLow, zoneHigh,
                         analysisATR, structureStatus);

   // Confirmation candle is rates[1], the last fully closed candle.
   bool candleTouchedZone = (rates[1].low <= zoneHigh &&
                             rates[1].high >= zoneLow);

   if(!candleTouchedZone)
   {
      g_status = symbol + ": waiting for Fibonacci retracement";
      return;
   }

   bool confirmation = false;
   if(bullishStructure)
   {
      bool engulf = InpUseEngulfing && BullishEngulfing(rates);
      bool reject = InpUseRejection && BullishRejection(rates);
      confirmation = (engulf || reject);

      // Avoid accepting a bullish pattern whose close is below the deep-zone edge.
      if(rates[1].close < zoneLow)
         confirmation = false;
   }
   else
   {
      bool engulf = InpUseEngulfing && BearishEngulfing(rates);
      bool reject = InpUseRejection && BearishRejection(rates);
      confirmation = (engulf || reject);

      if(rates[1].close > zoneHigh)
         confirmation = false;
   }

   if(!confirmation)
   {
      g_status = symbol + ": rejected: no closed-candle engulfing/rejection confirmation";
      return;
   }

   bool bullBOS = rates[1].close > high1;
   bool bearBOS = rates[1].close < low1;
   bool bullSweep = rates[1].low < low1 && rates[1].close > low1;
   bool bearSweep = rates[1].high > high1 && rates[1].close < high1;
   bool bullFVG = DetectBullishFVG(rates);
   bool bearFVG = DetectBearishFVG(rates);
   bool srConfluence = bullishStructure
                       ? MathAbs(rates[1].close - low1) <= analysisATR * 0.25
                       : MathAbs(rates[1].close - high1) <= analysisATR * 0.25;
   int signalScore = CalculateSignalScore(
                       candleTouchedZone, confirmation,
                       bullishStructure ? bullBOS : bearBOS,
                       bullishStructure ? bullSweep : bearSweep,
                       bullishStructure ? bullFVG : bearFVG,
                       srConfluence);
   string scoreReasons = BuildScoreReasons(
                       bullishStructure ? bullBOS : bearBOS,
                       bullishStructure ? bullSweep : bearSweep,
                       bullishStructure ? bullFVG : bearFVG,
                       srConfluence);

   MqlTick logTick;
   double logEntry=0.0, logSL=0.0, logTP=0.0;
   if(GetTick(symbol, logTick))
   {
      logEntry = bullishStructure ? logTick.ask : logTick.bid;
      logSL = bullishStructure ? swingLow-analysisATR*InpATRStopBuffer
                               : swingHigh+analysisATR*InpATRStopBuffer;
      double logRisk=MathAbs(logEntry-logSL);
      double logFibTP=bullishStructure
                      ? swingLow+impulseRange*InpFibExtension
                      : swingHigh-impulseRange*InpFibExtension;
      double logRRTp=bullishStructure
                     ? logEntry+logRisk*InpMinimumRR
                     : logEntry-logRisk*InpMinimumRR;
      logTP=bullishStructure ? MathMax(logFibTP,logRRTp)
                             : MathMin(logFibTP,logRRTp);
   }
   bool directionBOS=bullishStructure ? bullBOS : bearBOS;
   bool directionSweep=bullishStructure ? bullSweep : bearSweep;
   bool directionFVG=bullishStructure ? bullFVG : bearFVG;
   string candidateStatus=(signalScore < InpMinimumSignalScore)
                          ? "REJECTED_SCORE" : "QUALIFIED";
   g_candidateLogger.RecordCandidate(symbol,InpTimeframe,rates[1].time,
      bullishStructure,candidateStatus,signalScore,directionBOS,directionSweep,
      directionFVG,srConfluence,zoneLow,zoneHigh,logEntry,logSL,logTP,analysisATR);

   if(signalScore < InpMinimumSignalScore)
   {
      g_status = symbol + ": rejected by quality score " +
                 IntegerToString(signalScore) + "/100 | " + scoreReasons;
      Print(g_status);
      return;
   }

   double atr = analysisATR;
   if(atr <= 0.0)
   {
      g_status = symbol + ": ATR unavailable";
      return;
   }

   // Record every qualified closed-bar setup for review, even in signal-only mode.
   MqlTick signalTick;
   if(GetTick(symbol, signalTick))
   {
      double previewEntry = bullishStructure ? signalTick.ask : signalTick.bid;
      double previewSL = bullishStructure
                         ? swingLow - atr * InpATRStopBuffer
                         : swingHigh + atr * InpATRStopBuffer;
      double previewRisk = MathAbs(previewEntry - previewSL);
      double previewFibTP = bullishStructure
                            ? swingLow + impulseRange * InpFibExtension
                            : swingHigh - impulseRange * InpFibExtension;
      double previewRRTP = bullishStructure
                           ? previewEntry + previewRisk * InpMinimumRR
                           : previewEntry - previewRisk * InpMinimumRR;
      double previewTP = bullishStructure
                         ? MathMax(previewFibTP, previewRRTP)
                         : MathMin(previewFibTP, previewRRTP);
      DrawHistoricalSignal(symbol, bullishStructure, rates[1], signalScore,
                           previewEntry, previewSL, previewTP);
   }

   g_status = symbol + ": qualified " + IntegerToString(signalScore) +
              "/100 | " + scoreReasons;
   Print(g_status);

   if(!InpEnableTrading)
   {
      g_status += " | live trading disabled";
      return;
   }

   PlaceTrade(symbol, bullishStructure, swingLow, swingHigh, atr);
}

//---------------------------- Events --------------------------------
int OnInit()
{
   g_candidateLogger.Init();
   if(InpRiskPercent <= 0.0 || InpRiskPercent > 5.0 ||
      InpMinimumRR < 1.0 || InpMaxOpenPositions < 1 ||
      InpSwingLeftBars < 1 || InpSwingRightBars < 1 ||
      InpFibZoneShallow <= 0.0 || InpFibZoneDeep <= InpFibZoneShallow ||
      InpFibZoneDeep >= 1.0 || InpFibExtension <= 1.0 ||
      InpMaxDailyLossPercent <= 0.0 || InpMaxDailyLosingTrades < 1 ||
      InpATRPeriod < 2 || InpTimerSeconds < 1 ||
      InpTrailingATRMultiple <= 0.0 || InpBreakEvenAtR <= 0.0 ||
      InpMinimumSignalScore < 0 || InpMinimumSignalScore > 100)
   {
      Print("Invalid EA inputs. Check risk, Fibonacci and swing settings.");
      return INIT_PARAMETERS_INCORRECT;
   }

   string requested[];
   ushort separator = StringGetCharacter(",", 0);
   int parts = StringSplit(InpSymbolsCSV, separator, requested);

   if(parts <= 0)
   {
      Print("No symbols supplied in InpSymbolsCSV.");
      return INIT_FAILED;
   }

   ArrayResize(g_symbols, 0);

   for(int i = 0; i < parts; i++)
   {
      string resolved = ResolveBrokerSymbol(requested[i]);
      if(resolved == "")
      {
         Print("Could not resolve symbol: ", requested[i],
               ". Check broker Market Watch and symbol name.");
         continue;
      }

      bool duplicate = false;
      for(int j = 0; j < ArraySize(g_symbols); j++)
      {
         if(g_symbols[j] == resolved)
            duplicate = true;
      }

      if(!duplicate)
      {
         int newSize = ArraySize(g_symbols) + 1;
         ArrayResize(g_symbols, newSize);
         g_symbols[newSize - 1] = resolved;
         Print("NEXUS will monitor: ", resolved);
      }
   }

   if(ArraySize(g_symbols) == 0)
   {
      Print("No valid symbols resolved. EA initialisation failed.");
      return INIT_FAILED;
   }

   ArrayResize(g_lastBarTime, ArraySize(g_symbols));
   ArrayInitialize(g_lastBarTime, 0);

   trade.SetExpertMagicNumber(InpMagicNumber);
   trade.SetDeviationInPoints(InpDeviationPoints);

   ENUM_ACCOUNT_MARGIN_MODE marginMode =
      (ENUM_ACCOUNT_MARGIN_MODE)AccountInfoInteger(ACCOUNT_MARGIN_MODE);

   if(marginMode != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
   {
      Print("WARNING: This account is NETTING/EXCHANGE mode. Multiple entries ",
            "on the same symbol are merged into one position; five distinct ",
            "simultaneous positions require a HEDGING account. The EA will ",
            "still enforce its position cap as reported by MT5.");
   }
   else
   {
      Print("HEDGING account detected: up to ", InpMaxOpenPositions,
            " simultaneous EA positions are supported.");
   }

   UpdateDailyStatistics();
   EventSetTimer(MathMax(1, InpTimerSeconds));

   g_status = "Running - waiting for valid setup";
   Comment("NEXUS Fibonacci EA v1.03\\nWaiting for confirmed market structure on configured symbols.");
   Print("NEXUS Fibonacci EA v1.03 initialised. Symbols=",
         ArraySize(g_symbols), " timeframe=", EnumToString(InpTimeframe));

   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   Comment("");
}

void OnTick()
{
   // Timer performs the multi-symbol scan; tick event manages open positions.
   ManageOpenPositions();
}

void UpdateCandidateOutcomes()
{
   for(int i=0;i<ArraySize(g_symbols);i++)
   {
      MqlRates rates[];
      ArraySetAsSeries(rates,true);
      bool hasPending=g_candidateLogger.HasPendingForSymbol(g_symbols[i]);
      int requestedBars=hasPending ? MathMax(InpLookbackBars,100) : 2;
      int copied=CopyRates(g_symbols[i],InpTimeframe,0,requestedBars,rates);
      if(copied<2)
         continue;
      datetime oldestClosedBar=rates[copied-1].time;
      if(hasPending &&
         !g_candidateLogger.CanReplayHistory(g_symbols[i],oldestClosedBar,
                                            copied>=requestedBars))
         continue;
      int oldestClosedIndex=hasPending ? copied-1 : 1;
      for(int barIndex=oldestClosedIndex;barIndex>=1;barIndex--)
         g_candidateLogger.OnClosedBar(g_symbols[i],rates[barIndex]);
   }
}

void OnTimer()
{
   ManageOpenPositions();
   UpdateCandidateOutcomes();

   if(DailyRiskBlocked())
   {
      Comment("NEXUS Fibonacci EA v1.0\n", g_status,
              "\nDaily losses: ", g_dailyLossCount,
              "\nDaily closed P/L: ", DoubleToString(g_dailyClosedPnL, 2));
      return;
   }

   for(int i = 0; i < ArraySize(g_symbols); i++)
   {
      if(HasOpenEAPosition())
         break;

      ProcessSymbol(g_symbols[i]);
   }

   Comment("NEXUS Fibonacci EA v1.03",
           "\nStatus: ", g_status,
           "\nTimeframe: ", EnumToString(InpTimeframe),
           "\nRisk/trade: ", DoubleToString(InpRiskPercent, 2), "%",
           "\nMax simultaneous positions: ", InpMaxOpenPositions,
           "\nDaily losing trades: ", g_dailyLossCount,
           "\nDaily closed P/L: ", DoubleToString(g_dailyClosedPnL, 2),
           "\nEA floating P/L: ", DoubleToString(g_dailyFloatingPnL, 2),
           "\nSymbols: ", InpSymbolsCSV);
}
//+------------------------------------------------------------------+
