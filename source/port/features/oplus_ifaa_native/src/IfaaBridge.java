package com.android.romcompat;
import android.content.Context;
import android.os.*;
import android.util.Log;
import java.lang.reflect.*;
import java.util.List;
/** Route IFAA protocol commands to the installed OEM trusted payment HAL. */
public final class IfaaBridge {
    private static volatile Context context;
    private static volatile IBinder hal;
    private static final String SERVICE="vendor.oplus.hardware.biometrics.fingerprintpay.IFingerprintPay/default";
    private static final String DESCRIPTOR="vendor.oplus.hardware.biometrics.fingerprintpay.IFingerprintPay";
    public static void attach(Context c){context=c;}
    private static IBinder service()throws Exception {
        IBinder b=hal;
        if(b==null||!b.isBinderAlive()){
            b=(IBinder)Class.forName("android.os.ServiceManager").getMethod("getService",String.class).invoke(null,SERVICE);
            hal=b;
        }
        return b;
    }
    private static byte[] command(IBinder b,byte[] input)throws Exception {
        Parcel d=Parcel.obtain(),r=Parcel.obtain();
        try {
            d.writeInterfaceToken(DESCRIPTOR);d.writeByteArray(input);
            if(!b.transact(6,d,r,0))throw new RemoteException("invoke_command unavailable");
            r.readException();return r.createByteArray();
        }finally{r.recycle();d.recycle();}
    }
    private static int[] ids()throws Exception{
        long token=Binder.clearCallingIdentity();
        try {
        Context c=context;if(c==null)throw new IllegalStateException("service not attached");
        Object manager=c.getSystemService("fingerprint");
        List<?> list=(List<?>)manager.getClass().getMethod("getEnrolledFingerprints").invoke(manager);
        if(list==null)return new int[0];
        int[] ids=new int[list.size()];
        for(int i=0;i<ids.length;i++){
            Object fp=list.get(i);
            ids[i]=((Number)fp.getClass().getMethod("getBiometricId").invoke(fp)).intValue();
        }
        return ids;
        }finally{Binder.restoreCallingIdentity(token);}
    }
    public static boolean transact(int code,Parcel data,Parcel reply) {
        if((code!=1&&code!=3&&code!=4&&code!=9)||data==null||reply==null)return false;
        int position=data.dataPosition();
        try {
            IBinder b=service();if(b==null)return false;
            data.enforceInterface("org.ifaa.aidl.manager.IfaaManagerService");
            byte[] request=null,response=null;int[] list=null;
            if(code==4){request=data.createByteArray();response=command(b,request);}
            if(code==9){if(data.readInt()!=1){data.setDataPosition(position);return false;}list=ids();}
            reply.writeNoException();
            switch(code){
                case 1: reply.writeInt(17);break;
                case 3: reply.writeString("@IFAA_MODEL@");break;
                case 4: reply.writeByteArray(response);reply.writeByteArray(request);break;
                case 9: reply.writeIntArray(list);break;
            }
            return true;
        }catch(Exception e){data.setDataPosition(position);Log.w("RomIfaa","OEM transport failed",e);return false;}
    }
}
