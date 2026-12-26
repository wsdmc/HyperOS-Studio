.method private unbindBluetoothHeadsetService()V
    .locals 3

    :try_start_0
    sget-object v0, Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService;->TAG:Ljava/lang/String;

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    const-string v2, "unbindBluetoothHeadsetService mConnection = "

    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    iget-object v2, p0, Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService;->mConnection:Landroid/content/ServiceConnection;

    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/Object;)Ljava/lang/StringBuilder;

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    invoke-static {v0, v1}, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I

    iget-object v0, p0, Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService;->mBluetoothHeadsetService:Lcom/android/bluetooth/ble/app/IMiuiHeadsetService;

    if-eqz v0, :cond_0

    iget-object v1, p0, Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService;->mMiuiHeadsetCallbackCallBack:Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService$MiuiHeadsetCallback;

    const/4 v2, 0x0

    invoke-interface {v0, v1, v2}, Lcom/android/bluetooth/ble/app/IMiuiHeadsetService;->unregister(Lcom/android/bluetooth/ble/app/IMiuiHeadsetCallback;Landroid/bluetooth/BluetoothDevice;)V

    goto :goto_0

    :catch_0
    move-exception v0

    goto :goto_1

    :cond_0
    :goto_0
    iget-object v0, p0, Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService;->mConnection:Landroid/content/ServiceConnection;

    if-eqz v0, :cond_1

    iget-object v1, p0, Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService;->mContext:Landroid/content/Context;

    invoke-virtual {v1, v0}, Landroid/content/Context;->unbindService(Landroid/content/ServiceConnection;)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    :cond_1
    return-void

    :goto_1
    sget-object v1, Lcom/xiaomi/mxbluetoothsdk/service/MxBluetoothService;->TAG:Ljava/lang/String;

    const-string v2, "unbindBluetoothHeadsetService: "

    invoke-static {v1, v2, v0}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I

    return-void
.end method