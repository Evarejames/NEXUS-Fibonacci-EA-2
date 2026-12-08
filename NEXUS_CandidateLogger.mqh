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
   datetime last_bar_time;
   bool outcome_ready;
   double final_close;
   datetime final_time;
};

class CNexusCandidateLogger
{
private:
   string m_file;
   string m_state_file;
   NexusPendingCandidate m_pending[];
   string m_recorded_ids[];
   string m_qualified_ids[];
   string m_completed_ids[];

   int OpenAppend(string filename)
   {
      int handle = FileOpen(filename, FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI|
                            FILE_COMMON|FILE_SHARE_READ, ',');
      if(handle == INVALID_HANDLE)
      {
         Print("NEXUS logger: FileOpen failed for ",filename,
               ". Error=",GetLastError());
         return INVALID_HANDLE;
      }
      FileSeek(handle,0,SEEK_END);
      return handle;
   }

   int OpenEventAppend()
   {
      int handle=OpenAppend(m_file);
      if(handle==INVALID_HANDLE)
         return INVALID_HANDLE;
      if(FileSize(handle)==0)
      {
         uint bytes=FileWrite(handle,"event_type","candidate_id","event_time",
                              "symbol","timeframe","direction","status","score",
                              "bos","liquidity_sweep","fvg","sr_confluence",
                              "fib_zone_low","fib_zone_high","entry","stop_loss",
                              "take_profit","atr","bars_to_outcome","close_price",
                              "outcome_r","mfe_r","mae_r","tp_touched","sl_touched",
                              "same_bar_tp_sl_ambiguity");
         FileFlush(handle);
         if(bytes==0)
         {
            Print("NEXUS logger: failed to write CSV header. Error=",GetLastError());
            FileClose(handle);
            return INVALID_HANDLE;
         }
      }
      return handle;
   }

   int FindPending(string id)
   {
      for(int i=0;i<ArraySize(m_pending);i++)
      {
         if(m_pending[i].id==id)
            return i;
      }
      return -1;
   }

   bool ContainsId(string &ids[],string id)
   {
      for(int i=0;i<ArraySize(ids);i++)
      {
         if(ids[i]==id)
            return true;
      }
      return false;
   }

   void RememberId(string &ids[],string id)
   {
      if(ContainsId(ids,id))
         return;
      int n=ArraySize(ids);
      ArrayResize(ids,n+1);
      ids[n]=id;
   }

   void RemovePending(int index)
   {
      if(index>=0 && index<ArraySize(m_pending))
         ArrayRemove(m_pending,index,1);
   }

   bool WriteCandidateRow(string id,datetime signalTime,string symbol,
                          ENUM_TIMEFRAMES timeframe,bool isBuy,string status,
                          int score,bool bos,bool sweep,bool fvg,bool sr,
                          double zoneLow,double zoneHigh,double entry,
                          double sl,double tp,double atr)
   {
      int h=OpenEventAppend();
      if(h==INVALID_HANDLE)
         return false;
      int digits=(int)SymbolInfoInteger(symbol,SYMBOL_DIGITS);
      uint bytes=FileWrite(h,"CANDIDATE",id,
                           TimeToString(signalTime,TIME_DATE|TIME_SECONDS),
                           symbol,EnumToString(timeframe),(isBuy?"BUY":"SELL"),
                           status,score,(bos?1:0),(sweep?1:0),(fvg?1:0),(sr?1:0),
                           DoubleToString(zoneLow,digits),
                           DoubleToString(zoneHigh,digits),
                           DoubleToString(entry,digits),DoubleToString(sl,digits),
                           DoubleToString(tp,digits),DoubleToString(atr,digits),
                           0,"","","","","","","");
      FileFlush(h);
      FileClose(h);
      if(bytes==0)
         Print("NEXUS logger: candidate row write failed. Error=",GetLastError());
      return bytes>0;
   }

   bool PersistPendingState(int index)
   {
      if(index<0 || index>=ArraySize(m_pending))
         return false;
      int h=OpenAppend(m_state_file);
      if(h==INVALID_HANDLE)
         return false;

      NexusPendingCandidate candidate=m_pending[index];
      uint bytes=FileWrite(h,"UPSERT",candidate.id,candidate.symbol,
                           (long)candidate.signal_time,(candidate.is_buy?1:0),
                           DoubleToString(candidate.entry,16),
                           DoubleToString(candidate.sl,16),
                           DoubleToString(candidate.tp,16),
                           DoubleToString(candidate.risk,16),
                           DoubleToString(candidate.max_high,16),
                           DoubleToString(candidate.min_low,16),
                           candidate.bars_seen,candidate.score,
                           (long)candidate.last_bar_time,
                           (candidate.outcome_ready?1:0),
                           DoubleToString(candidate.final_close,16),
                           (long)candidate.final_time);
      FileFlush(h);
      FileClose(h);
      if(bytes==0)
         Print("NEXUS logger: pending state write failed for ",candidate.id,
               ". Error=",GetLastError());
      return bytes>0;
   }

   bool RemovePendingState(string id)
   {
      int h=OpenAppend(m_state_file);
      if(h==INVALID_HANDLE)
         return false;
      uint bytes=FileWrite(h,"REMOVE",id);
      FileFlush(h);
      FileClose(h);
      if(bytes==0)
         Print("NEXUS logger: pending state removal failed for ",id,
               ". Error=",GetLastError());
      return bytes>0;
   }

   bool WriteOutcome(int index)
   {
      if(index<0 || index>=ArraySize(m_pending))
         return false;
      NexusPendingCandidate candidate=m_pending[index];
      if(ContainsId(m_completed_ids,candidate.id))
         return true;

      int h=OpenEventAppend();
      if(h==INVALID_HANDLE)
         return false;
      int digits=(int)SymbolInfoInteger(candidate.symbol,SYMBOL_DIGITS);
      double closeR=candidate.is_buy
                    ? (candidate.final_close-candidate.entry)/candidate.risk
                    : (candidate.entry-candidate.final_close)/candidate.risk;
      double mfe=candidate.is_buy
                 ? (candidate.max_high-candidate.entry)/candidate.risk
                 : (candidate.entry-candidate.min_low)/candidate.risk;
      double mae=candidate.is_buy
                 ? (candidate.entry-candidate.min_low)/candidate.risk
                 : (candidate.max_high-candidate.entry)/candidate.risk;
      bool tpTouched=candidate.is_buy
                     ? candidate.max_high>=candidate.tp
                     : candidate.min_low<=candidate.tp;
      bool slTouched=candidate.is_buy
                     ? candidate.min_low<=candidate.sl
                     : candidate.max_high>=candidate.sl;
      uint bytes=FileWrite(h,"OUTCOME_8BAR",candidate.id,
                           TimeToString(candidate.final_time,TIME_DATE|TIME_SECONDS),
                           candidate.symbol,"","","OBSERVED",candidate.score,
                           "","","","","","","","","","",candidate.bars_seen,
                           DoubleToString(candidate.final_close,digits),
                           DoubleToString(closeR,4),DoubleToString(mfe,4),
                           DoubleToString(mae,4),(tpTouched?1:0),(slTouched?1:0),
                           (tpTouched && slTouched?1:0));
      FileFlush(h);
      FileClose(h);
      if(bytes==0)
      {
         Print("NEXUS logger: outcome row write failed for ",candidate.id,
               ". Error=",GetLastError());
         return false;
      }
      RememberId(m_completed_ids,candidate.id);
      return true;
   }

   bool WriteInterruptedOutcome(string id)
   {
      if(ContainsId(m_completed_ids,id))
         return true;
      int h=OpenEventAppend();
      if(h==INVALID_HANDLE)
         return false;
      uint bytes=FileWrite(h,"OUTCOME_INTERRUPTED",id,
                           TimeToString(TimeCurrent(),TIME_DATE|TIME_SECONDS),
                           "","","","INTERRUPTED","","","","","","","","","","",
                           "","","","","","","","","");
      FileFlush(h);
      FileClose(h);
      if(bytes==0)
      {
         Print("NEXUS logger: interrupted outcome write failed for ",id,
               ". Error=",GetLastError());
         return false;
      }
      RememberId(m_completed_ids,id);
      return true;
   }

   void LoadExistingEvents()
   {
      if(!FileIsExist(m_file,FILE_COMMON))
         return;
      int h=FileOpen(m_file,FILE_READ|FILE_CSV|FILE_ANSI|FILE_COMMON,',');
      if(h==INVALID_HANDLE)
      {
         Print("NEXUS logger: could not read existing events. Error=",GetLastError());
         return;
      }
      while(!FileIsEnding(h))
      {
         string eventType=FileReadString(h);
         if(FileIsEnding(h) && eventType=="")
            break;
         string id=FileReadString(h);
         if(eventType=="CANDIDATE")
            RememberId(m_recorded_ids,id);
         else if(eventType=="OUTCOME_8BAR" ||
                 eventType=="OUTCOME_INTERRUPTED")
            RememberId(m_completed_ids,id);
         for(int field=2;field<26 && !FileIsEnding(h);field++)
         {
            string value=FileReadString(h);
            if(eventType=="CANDIDATE" && field==6 && value=="QUALIFIED")
               RememberId(m_qualified_ids,id);
         }
      }
      FileClose(h);
   }

   bool LoadPendingState()
   {
      if(!FileIsExist(m_state_file,FILE_COMMON))
         return true;
      int h=FileOpen(m_state_file,FILE_READ|FILE_CSV|FILE_ANSI|FILE_COMMON,',');
      if(h==INVALID_HANDLE)
      {
         Print("NEXUS logger: could not restore pending state. Error=",GetLastError());
         return false;
      }

      while(!FileIsEnding(h))
      {
         string action=FileReadString(h);
         if(FileIsEnding(h) && action=="")
            break;
         if(action=="REMOVE")
         {
            string removedId=FileReadString(h);
            RemovePending(FindPending(removedId));
            continue;
         }
         if(action!="UPSERT")
         {
            Print("NEXUS logger: invalid pending-state record; recovery stopped.");
            FileClose(h);
            return false;
         }

         NexusPendingCandidate candidate;
         candidate.id=FileReadString(h);
         candidate.symbol=FileReadString(h);
         candidate.signal_time=(datetime)StringToInteger(FileReadString(h));
         candidate.is_buy=(StringToInteger(FileReadString(h))!=0);
         candidate.entry=StringToDouble(FileReadString(h));
         candidate.sl=StringToDouble(FileReadString(h));
         candidate.tp=StringToDouble(FileReadString(h));
         candidate.risk=StringToDouble(FileReadString(h));
         candidate.max_high=StringToDouble(FileReadString(h));
         candidate.min_low=StringToDouble(FileReadString(h));
         candidate.bars_seen=(int)StringToInteger(FileReadString(h));
         candidate.score=(int)StringToInteger(FileReadString(h));
         candidate.last_bar_time=(datetime)StringToInteger(FileReadString(h));
         candidate.outcome_ready=(StringToInteger(FileReadString(h))!=0);
         candidate.final_close=StringToDouble(FileReadString(h));
         candidate.final_time=(datetime)StringToInteger(FileReadString(h));

         if(candidate.id=="" || candidate.symbol=="" || candidate.risk<=0.0 ||
            candidate.bars_seen<0 || candidate.bars_seen>8)
         {
            Print("NEXUS logger: invalid pending state for ",candidate.id,
                  "; recovery stopped.");
            FileClose(h);
            return false;
         }
         int index=FindPending(candidate.id);
         if(index<0)
         {
            index=ArraySize(m_pending);
            ArrayResize(m_pending,index+1);
         }
         m_pending[index]=candidate;
      }
      FileClose(h);

      for(int i=ArraySize(m_pending)-1;i>=0;i--)
      {
         if(ContainsId(m_completed_ids,m_pending[i].id))
         {
            if(RemovePendingState(m_pending[i].id))
               RemovePending(i);
         }
         else if(!ContainsId(m_recorded_ids,m_pending[i].id))
         {
            Print("NEXUS logger: restored state has no candidate event for ",
                  m_pending[i].id,"; keeping state for review.");
         }
      }
      return true;
   }

   void MarkUnrestorableCandidatesInterrupted()
   {
      for(int i=0;i<ArraySize(m_qualified_ids);i++)
      {
         string id=m_qualified_ids[i];
         if(ContainsId(m_completed_ids,id) || FindPending(id)>=0)
            continue;
         WriteInterruptedOutcome(id);
      }
   }

   void FinishReadyOutcomes()
   {
      for(int i=ArraySize(m_pending)-1;i>=0;i--)
      {
         if(!m_pending[i].outcome_ready)
            continue;
         string id=m_pending[i].id;
         if(!WriteOutcome(i))
            continue;
         if(RemovePendingState(id))
            RemovePending(i);
      }
   }

public:
   void Init(string filename="NEXUS_candidates_outcomes.csv")
   {
      m_file=filename;
      m_state_file=filename+".pending.csv";
      ArrayResize(m_pending,0);
      ArrayResize(m_recorded_ids,0);
      ArrayResize(m_qualified_ids,0);
      ArrayResize(m_completed_ids,0);
      int h=OpenEventAppend();
      if(h!=INVALID_HANDLE)
         FileClose(h);
      LoadExistingEvents();
      if(LoadPendingState())
         MarkUnrestorableCandidatesInterrupted();
      FinishReadyOutcomes();
      Print("NEXUS logger output: Common\\Files\\",m_file);
      Print("NEXUS logger pending state: Common\\Files\\",m_state_file);
   }

   void RecordCandidate(string symbol,ENUM_TIMEFRAMES timeframe,
                        datetime signalTime,bool isBuy,string status,
                        int score,bool bos,bool sweep,bool fvg,bool sr,
                        double zoneLow,double zoneHigh,double entry,
                        double sl,double tp,double atr)
   {
      string id=symbol+"_"+IntegerToString((int)timeframe)+"_"+
                IntegerToString((long)signalTime);
      if(ContainsId(m_recorded_ids,id))
         return;
      if(!WriteCandidateRow(id,signalTime,symbol,timeframe,isBuy,status,score,
                            bos,sweep,fvg,sr,zoneLow,zoneHigh,entry,sl,tp,atr))
         return;
      RememberId(m_recorded_ids,id);
      if(status!="QUALIFIED" || entry<=0.0 || sl<=0.0 || tp<=0.0 ||
         !MathIsValidNumber(entry) || !MathIsValidNumber(sl) ||
         !MathIsValidNumber(tp) || MathAbs(entry-sl)<=0.0)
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
      m_pending[n].last_bar_time=signalTime;
      m_pending[n].outcome_ready=false;
      m_pending[n].final_close=0.0;
      m_pending[n].final_time=0;
      PersistPendingState(n);
   }

   bool HasPendingForSymbol(string symbol)
   {
      for(int i=0;i<ArraySize(m_pending);i++)
      {
         if(m_pending[i].symbol==symbol)
            return true;
      }
      return false;
   }

   bool CanReplayHistory(string symbol,datetime oldestClosedBar,
                         bool fullWindowAvailable)
   {
      for(int i=ArraySize(m_pending)-1;i>=0;i--)
      {
         if(m_pending[i].symbol!=symbol ||
            m_pending[i].last_bar_time>=oldestClosedBar)
            continue;
         if(!fullWindowAvailable)
            return false;

         string id=m_pending[i].id;
         if(!WriteInterruptedOutcome(id))
            return false;
         if(!RemovePendingState(id))
            return false;
         RemovePending(i);
      }
      return true;
   }

   void OnClosedBar(string symbol,MqlRates &closedBar)
   {
      for(int i=ArraySize(m_pending)-1;i>=0;i--)
      {
         if(m_pending[i].symbol!=symbol ||
            closedBar.time<=m_pending[i].signal_time)
            continue;

         if(m_pending[i].outcome_ready)
         {
            string readyId=m_pending[i].id;
            if(WriteOutcome(i) && RemovePendingState(readyId))
               RemovePending(i);
            continue;
         }
         if(closedBar.time<=m_pending[i].last_bar_time)
            continue;

         m_pending[i].bars_seen++;
         m_pending[i].max_high=MathMax(m_pending[i].max_high,closedBar.high);
         m_pending[i].min_low=MathMin(m_pending[i].min_low,closedBar.low);
         m_pending[i].last_bar_time=closedBar.time;
         if(m_pending[i].bars_seen>=8)
         {
            m_pending[i].outcome_ready=true;
            m_pending[i].final_close=closedBar.close;
            m_pending[i].final_time=closedBar.time;
         }
         if(!PersistPendingState(i))
            continue;
         if(m_pending[i].outcome_ready)
         {
            string readyId=m_pending[i].id;
            if(WriteOutcome(i) && RemovePendingState(readyId))
               RemovePending(i);
         }
      }
   }
};
#endif
