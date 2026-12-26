package android.provider;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import android.content.ContentResolver;
public final class Settings {private Settings(){}public static final class Secure {
public static final ConcurrentHashMap<Integer,String> values=new ConcurrentHashMap<>();
public static volatile int writes,readUser=-1,writeUser=-1;public static volatile boolean failWrite,failReadAfterWrite,mismatch;public static CountDownLatch entered,release;
private Secure(){}
public static String getStringForUser(ContentResolver r,String key,int u) {assert key.equals("display_single_pulse_eyeprotection_switch");assert Thread.currentThread().getName().equals("flicker-settings-page-io");readUser=u;if(failReadAfterWrite && writes>1)throw new SecurityException("test read denied");if(entered!=null){entered.countDown();try{assert release.await(5,TimeUnit.SECONDS);}catch(InterruptedException e){throw new AssertionError(e);}}return values.get(u);}
public static boolean putStringForUser(ContentResolver r,String key,String value,int u){assert key.equals("display_single_pulse_eyeprotection_switch");assert Thread.currentThread().getName().equals("flicker-settings-page-io");if(failWrite)throw new SecurityException("test denied");++writes;writeUser=u;values.put(u,mismatch?"1":value);return true;}
}}
