package android.os;
import java.util.concurrent.LinkedBlockingQueue;
public final class Handler {public static final LinkedBlockingQueue<Runnable> work=new LinkedBlockingQueue<>();public Handler(Looper l){}public boolean post(Runnable r){return work.offer(r);}}
