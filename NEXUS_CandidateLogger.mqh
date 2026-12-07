// NEXUS candidate/outcome event logger. CSV is written to the MT5 Common\Files folder.
#ifndef NEXUS_CANDIDATE_LOGGER_MQH
#define NEXUS_CANDIDATE_LOGGER_MQH

struct NexusPendingCandidate
{
   string id;
   string symbol;
   datetime signal_time;
   bool is_buy;
   double entry;
   double sl;
   double tp;
   double risk;
   double max_high;
   double min_low;
   int bars_seen;
   int score;
};

class CNexusCandidateLogger
{
private:
   string m_file;
   NexusPendingCandidate m_pending[];

   int OpenAppend()
   {
      int handle = FileOpen(m_file, FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON|FILE_SHARE_READ, ',');
      if(handle == INVALID_HANDLE)
      {
         Print("NEXUS logger: FileOpen failed. Error=", GetLastError());
         return INVALID_HANDLE;
      }
      if(FileSize(handle) == 0)
      {
         FileWrite(handle, "event_type","candidate_id","event_time","symbol","timeframe",
                   "direction","status","score","bos","liquidity_sweep","fvg","sr_confluence",
                   "fib_zone_low","fib_zone_high","entry","stop_loss","take_profit","atr",
                   "bars_to_outcome","close_price","outcome_r","mfe_r","mae_r",
                   "tp_touched","sl_touched","same_bar_tp_sl_ambiguity");
      }
      FileSeek(handle, 0, SEEK_END);
      return handle;
   }

   void WriteCandidateRow(string id, datetime signalTime, string symbol,
                          ENUM_TIMEFRAMES timeframe, bool isBuy, string status,
                          int score, bool bos, bool sweep, bool fvg, bool sr,
                          double zoneLow, double zoneHigh, double entry,
                          double sl, double tp, double atr)
   {
      int h=OpenAppend();
      if(h==INVALID_HANDLE) return;
      int digits=(int)SymbolInfoInteger(symbol,SYMBOL_DIGITS);
      FileWrite(h,"CANDIDATE",id,TimeToString(signalTime,TIME_DATE|TIME_SECONDS),
                symbol,EnumToString(timeframe),(isBuy?"BUY":"SELL"),status,score,
                (bos?1:0),(sweep?1:0),(fvg?1:0),(sr?1:0),
                DoubleToString(zoneLow,_Digits),DoubleToString(zoneHigh,_Digits),
                DoubleToString(entry,_Digits),DoubleToString(sl,_Digits),
                DoubleToString(tp,_Digits),DoubleToString(atr,_Digits),
                0,"","","","","","","");
      FileClose(h);
   }

public:
   void Init(string filename="NEXUS_candidates_outcomes.csv")
   {
      m_file=filename;
      ArrayResize(m_pending,0);
      int h=OpenAppend();
      if(h!=INVALID_HANDLE) FileClose(h);
      Print("NEXUS logger output: Common\\Files\\",m_file);
   }

   void RecordCandidate(string symbol, ENUM_TIMEFRAMES timeframe,
                        datetime signalTime, bool isBuy, string status,
                        int score, bool bos, bool sweep, bool fvg, bool sr,
                        double zoneLow, double zoneHigh, double entry,
                        double sl, double tp, double atr)
   {
      string id=symbol+"_"+IntegerToString((int)timeframe)+"_"+
                IntegerToString((int)signalTime)+"_"+IntegerToString(ArraySize(m_pending));
      WriteCandidateRow(id,signalTime,symbol,timeframe,isBuy,status,score,
                        bos,sweep,fvg,sr,zoneLow,zoneHigh,entry,sl,tp,atr);
      if(status!="QUALIFIED" || entry<=0.0 || sl<=0.0 || tp<=0.0 || MathAbs(entry-sl)<=0.0)
         return;

      int n=ArraySize(m_pending);
      ArrayResize(m_pending,n+1);
      m_pending[n].id=id;
      m_pending[n].symbol=symbol;
      m_pending[n].signal_time=signalTime;
      m_pending[n].is_buy=isBuy;
      m_pending[n].entry=entry;
      m_pending[n].sl=sl;
      m_pending[n].tp=tp;
      m_pending[n].risk=MathAbs(entry-sl);
      m_pending[n].max_high=entry;
      m_pending[n].min_low=entry;
      m_pending[n].bars_seen=0;
      m_pending[n].score=score;
   }

   // Call exactly once for each newly closed bar of each monitored symbol.
   void OnClosedBar(string symbol, MqlRates &closedBar)
   {
      for(int i=ArraySize(m_pending)-1;i>=0;i--)
      {
         if(m_pending[i].symbol!=symbol || closedBar.time<=m_pending[i].signal_time)
            continue;
         m_pending[i].bars_seen++;
         m_pending[i].max_high=MathMax(m_pending[i].max_high,closedBar.high);
         m_pending[i].min_low=MathMin(m_pending[i].min_low,closedBar.low);
         if(m_pending[i].bars_seen<8) continue;

         double risk=m_pending[i].risk;
         int digits=(int)SymbolInfoInteger(symbol,SYMBOL_DIGITS);
         double closeR=m_pending[i].is_buy
                       ? (closedBar.close-m_pending[i].entry)/risk
                       : (m_pending[i].entry-closedBar.close)/risk;
         double mfe=m_pending[i].is_buy
                    ? (m_pending[i].max_high-m_pending[i].entry)/risk
                    : (m_pending[i].entry-m_pending[i].min_low)/risk;
         double mae=m_pending[i].is_buy
                    ? (m_pending[i].entry-m_pending[i].min_low)/risk
                    : (m_pending[i].max_high-m_pending[i].entry)/risk;
         bool tpTouched=m_pending[i].is_buy
                        ? m_pending[i].max_high>=m_pending[i].tp
                        : m_pending[i].min_low<=m_pending[i].tp;
         bool slTouched=m_pending[i].is_buy
                        ? m_pending[i].min_low<=m_pending[i].sl
                        : m_pending[i].max_high>=m_pending[i].sl;
         int h=OpenAppend();
         if(h!=INVALID_HANDLE)
         {
            FileWrite(h,"OUTCOME_8BAR",m_pending[i].id,
                      TimeToString(closedBar.time,TIME_DATE|TIME_SECONDS),
                      symbol,"","", "OBSERVED",m_pending[i].score,
                      "","","","","","","","","",m_pending[i].bars_seen,
                      DoubleToString(closedBar.close,digits),
                      DoubleToString(closeR,4),DoubleToString(mfe,4),DoubleToString(mae,4),
                      (tpTouched?1:0),(slTouched?1:0),(tpTouched && slTouched?1:0));
            FileClose(h);
         }
         ArrayRemove(m_pending,i,1);
      }
   }
};
#endif
