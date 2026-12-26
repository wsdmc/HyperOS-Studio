package research.flicker.v3;

/** Request-level lifecycle. The Android worker serializes drive() calls. */
public final class PulseRequests {
    public static final int MODE=0xf301, COOKIE=0x465633, REQUEST_MASK=7;
    public interface Backend { void issue(int ui) throws Exception; void recompute() throws Exception; }
    public enum Phase { IDLE, PENDING, SUSPENDED, CALL_RETURNED_UNCONFIRMED, FAILED_UNCONFIRMED }
    private long sequence,attempted;
    private int user=-1,choice=-1;
    private boolean screenOn;
    private volatile Phase phase=Phase.IDLE;
    private volatile boolean mayHaveChanged;
    private volatile int lastError;
    public static int parse(String raw) {return "0".equals(raw)?0:"1".equals(raw)?1:"2".equals(raw)?2:-1;}
    public synchronized long update(int numericUser,int ui,boolean on,boolean explicitChange) {
        if(numericUser<0||ui<0||ui>2)ui=-1;
        if(explicitChange||user!=numericUser||choice!=ui||screenOn!=on){
            user=numericUser;choice=ui;screenOn=on;++sequence;
            phase=ui<0?Phase.IDLE:on?Phase.PENDING:Phase.SUSPENDED;
        }
        return sequence;
    }
    public synchronized void suspend(){++sequence;screenOn=false;phase=Phase.SUSPENDED;}
    public synchronized long sequence(){return sequence;}
    public Phase phase(){return phase;}
    public boolean mayHaveChanged(){return mayHaveChanged;}
    public int lastError(){return lastError;}
    public long drive(Backend backend) {
        final long ticket;final int ui;
        synchronized(this){if(choice<0||!screenOn||attempted==sequence)return 0;
            ticket=sequence;ui=choice;attempted=ticket;}
        int error=0;
        try {mayHaveChanged=true;backend.issue(ui);}catch(Exception failure){error=-5;}
        synchronized(this){lastError=error;if(ticket==sequence)
            phase=error==0?Phase.CALL_RETURNED_UNCONFIRMED:Phase.FAILED_UNCONFIRMED;}
        // Recompute uses Xiaomi's actual DPC policy. No setTemporaryBrightness,
        // logical-to-DBV guess or floor(normalized float) is introduced.
        if(error==0&&current(ticket)){try{backend.recompute();}catch(Exception failure){lastError=-5;}}
        return error==0?ticket:0;
    }
    public synchronized boolean current(long ticket){return ticket==sequence&&choice>=0&&screenOn;}
}
