.class public final Lcom/android/romcompat/IfaaBridge;
.super Ljava/lang/Object;
.source "IfaaBridge.java"


# static fields
.field private static final DESCRIPTOR:Ljava/lang/String; = "vendor.oplus.hardware.biometrics.fingerprintpay.IFingerprintPay"

.field private static final SERVICE:Ljava/lang/String; = "vendor.oplus.hardware.biometrics.fingerprintpay.IFingerprintPay/default"

.field private static volatile context:Landroid/content/Context;

.field private static volatile hal:Landroid/os/IBinder;


# direct methods
.method public constructor <init>()V
    .locals 0

    .line 8
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method

.method public static attach(Landroid/content/Context;)V
    .locals 0

    .line 13
    sput-object p0, Lcom/android/romcompat/IfaaBridge;->context:Landroid/content/Context;

    return-void
.end method

.method private static command(Landroid/os/IBinder;[B)[B
    .locals 3
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 23
    invoke-static {}, Landroid/os/Parcel;->obtain()Landroid/os/Parcel;

    move-result-object v0

    invoke-static {}, Landroid/os/Parcel;->obtain()Landroid/os/Parcel;

    move-result-object v1

    .line 25
    :try_start_0
    const-string v2, "vendor.oplus.hardware.biometrics.fingerprintpay.IFingerprintPay"

    invoke-virtual {v0, v2}, Landroid/os/Parcel;->writeInterfaceToken(Ljava/lang/String;)V

    invoke-virtual {v0, p1}, Landroid/os/Parcel;->writeByteArray([B)V

    .line 26
    const/4 p1, 0x6

    const/4 v2, 0x0

    invoke-interface {p0, p1, v0, v1, v2}, Landroid/os/IBinder;->transact(ILandroid/os/Parcel;Landroid/os/Parcel;I)Z

    move-result p0

    if-eqz p0, :cond_0

    .line 27
    invoke-virtual {v1}, Landroid/os/Parcel;->readException()V

    invoke-virtual {v1}, Landroid/os/Parcel;->createByteArray()[B

    move-result-object p0
    :try_end_0
    .catchall {:try_start_0 .. :try_end_0} :catchall_0

    .line 28
    invoke-virtual {v1}, Landroid/os/Parcel;->recycle()V

    invoke-virtual {v0}, Landroid/os/Parcel;->recycle()V

    .line 27
    return-object p0

    .line 26
    :cond_0
    :try_start_1
    new-instance p0, Landroid/os/RemoteException;

    const-string p1, "invoke_command unavailable"

    invoke-direct {p0, p1}, Landroid/os/RemoteException;-><init>(Ljava/lang/String;)V

    throw p0
    :try_end_1
    .catchall {:try_start_1 .. :try_end_1} :catchall_0

    .line 28
    :catchall_0
    move-exception p0

    invoke-virtual {v1}, Landroid/os/Parcel;->recycle()V

    invoke-virtual {v0}, Landroid/os/Parcel;->recycle()V

    throw p0
.end method

.method private static ids()[I
    .locals 9
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 31
    sget-object v0, Lcom/android/romcompat/IfaaBridge;->context:Landroid/content/Context;

    if-eqz v0, :cond_1

    .line 32
    const-string v1, "fingerprint"

    invoke-virtual {v0, v1}, Landroid/content/Context;->getSystemService(Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v0

    .line 33
    invoke-virtual {v0}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v1

    const-string v2, "getEnrolledFingerprints"

    const/4 v3, 0x0

    new-array v4, v3, [Ljava/lang/Class;

    invoke-virtual {v1, v2, v4}, Ljava/lang/Class;->getMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;

    move-result-object v1

    new-array v2, v3, [Ljava/lang/Object;

    invoke-virtual {v1, v0, v2}, Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v0

    check-cast v0, Ljava/util/List;

    .line 34
    invoke-interface {v0}, Ljava/util/List;->size()I

    move-result v1

    new-array v2, v1, [I

    .line 35
    move v4, v3

    :goto_0
    if-ge v4, v1, :cond_0

    .line 36
    invoke-interface {v0, v4}, Ljava/util/List;->get(I)Ljava/lang/Object;

    move-result-object v5

    .line 37
    invoke-virtual {v5}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v6

    const-string v7, "getBiometricId"

    new-array v8, v3, [Ljava/lang/Class;

    invoke-virtual {v6, v7, v8}, Ljava/lang/Class;->getMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;

    move-result-object v6

    new-array v7, v3, [Ljava/lang/Object;

    invoke-virtual {v6, v5, v7}, Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v5

    check-cast v5, Ljava/lang/Number;

    invoke-virtual {v5}, Ljava/lang/Number;->intValue()I

    move-result v5

    aput v5, v2, v4

    .line 35
    add-int/lit8 v4, v4, 0x1

    goto :goto_0

    .line 39
    :cond_0
    return-object v2

    .line 31
    :cond_1
    new-instance v0, Ljava/lang/IllegalStateException;

    const-string v1, "service not attached"

    invoke-direct {v0, v1}, Ljava/lang/IllegalStateException;-><init>(Ljava/lang/String;)V

    throw v0
.end method

.method private static service()Landroid/os/IBinder;
    .locals 3
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 15
    sget-object v0, Lcom/android/romcompat/IfaaBridge;->hal:Landroid/os/IBinder;

    .line 16
    if-eqz v0, :cond_0

    invoke-interface {v0}, Landroid/os/IBinder;->isBinderAlive()Z

    move-result v1

    if-nez v1, :cond_1

    .line 17
    :cond_0
    const-string v0, "android.os.ServiceManager"

    invoke-static {v0}, Ljava/lang/Class;->forName(Ljava/lang/String;)Ljava/lang/Class;

    move-result-object v0

    const-class v1, Ljava/lang/String;

    filled-new-array {v1}, [Ljava/lang/Class;

    move-result-object v1

    const-string v2, "getService"

    invoke-virtual {v0, v2, v1}, Ljava/lang/Class;->getMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;

    move-result-object v0

    const-string v1, "vendor.oplus.hardware.biometrics.fingerprintpay.IFingerprintPay/default"

    filled-new-array {v1}, [Ljava/lang/Object;

    move-result-object v1

    const/4 v2, 0x0

    invoke-virtual {v0, v2, v1}, Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v0

    check-cast v0, Landroid/os/IBinder;

    .line 18
    sput-object v0, Lcom/android/romcompat/IfaaBridge;->hal:Landroid/os/IBinder;

    .line 20
    :cond_1
    return-object v0
.end method

.method public static transact(ILandroid/os/Parcel;Landroid/os/Parcel;)Z
    .locals 7

    .line 42
    const/16 v0, 0x9

    const/4 v1, 0x4

    const/4 v2, 0x0

    const/4 v3, 0x1

    if-eq p0, v3, :cond_0

    const/4 v4, 0x3

    if-eq p0, v4, :cond_0

    if-eq p0, v1, :cond_0

    if-ne p0, v0, :cond_6

    :cond_0
    if-eqz p1, :cond_6

    if-nez p2, :cond_1

    goto :goto_2

    .line 43
    :cond_1
    invoke-virtual {p1}, Landroid/os/Parcel;->dataPosition()I

    move-result v4

    .line 45
    :try_start_0
    invoke-static {}, Lcom/android/romcompat/IfaaBridge;->service()Landroid/os/IBinder;

    move-result-object v5

    if-nez v5, :cond_2

    return v2

    .line 46
    :cond_2
    const-string v6, "org.ifaa.aidl.manager.IfaaManagerService"

    invoke-virtual {p1, v6}, Landroid/os/Parcel;->enforceInterface(Ljava/lang/String;)V

    .line 47
    nop

    .line 48
    const/4 v6, 0x0

    if-ne p0, v1, :cond_3

    invoke-virtual {p1}, Landroid/os/Parcel;->createByteArray()[B

    move-result-object v1

    invoke-static {v5, v1}, Lcom/android/romcompat/IfaaBridge;->command(Landroid/os/IBinder;[B)[B

    move-result-object v5

    goto :goto_0

    :cond_3
    move-object v1, v6

    move-object v5, v1

    .line 49
    :goto_0
    if-ne p0, v0, :cond_5

    invoke-virtual {p1}, Landroid/os/Parcel;->readInt()I

    move-result v0

    if-eq v0, v3, :cond_4

    invoke-virtual {p1, v4}, Landroid/os/Parcel;->setDataPosition(I)V

    return v2

    :cond_4
    invoke-static {}, Lcom/android/romcompat/IfaaBridge;->ids()[I

    move-result-object v6

    .line 50
    :cond_5
    invoke-virtual {p2}, Landroid/os/Parcel;->writeNoException()V

    .line 51
    sparse-switch p0, :sswitch_data_0

    goto :goto_1

    .line 55
    :sswitch_0
    invoke-virtual {p2, v6}, Landroid/os/Parcel;->writeIntArray([I)V

    goto :goto_1

    .line 54
    :sswitch_1
    invoke-virtual {p2, v5}, Landroid/os/Parcel;->writeByteArray([B)V

    invoke-virtual {p2, v1}, Landroid/os/Parcel;->writeByteArray([B)V

    goto :goto_1

    .line 53
    :sswitch_2
    const-string p0, "ONEPLUS-R23821"

    invoke-virtual {p2, p0}, Landroid/os/Parcel;->writeString(Ljava/lang/String;)V

    goto :goto_1

    .line 52
    :sswitch_3
    const/16 p0, 0x11

    invoke-virtual {p2, p0}, Landroid/os/Parcel;->writeInt(I)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    .line 57
    :goto_1
    return v3

    .line 58
    :catch_0
    move-exception p0

    invoke-virtual {p1, v4}, Landroid/os/Parcel;->setDataPosition(I)V

    const-string p1, "RomIfaa"

    const-string p2, "OEM transport failed"

    invoke-static {p1, p2, p0}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I

    return v2

    .line 42
    :cond_6
    :goto_2
    return v2

    nop

    :sswitch_data_0
    .sparse-switch
        0x1 -> :sswitch_3
        0x3 -> :sswitch_2
        0x4 -> :sswitch_1
        0x9 -> :sswitch_0
    .end sparse-switch
.end method
