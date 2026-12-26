.class Lcom/android/romcompat/FodEvents$1;
.super Landroid/content/BroadcastReceiver;
.source "FodEvents.java"


# annotations
.annotation system Ldalvik/annotation/EnclosingMethod;
    value = Lcom/android/romcompat/FodEvents;->attach(Ljava/lang/Object;)V
.end annotation

.annotation system Ldalvik/annotation/InnerClass;
    accessFlags = 0x0
    name = null
.end annotation


# instance fields
.field final synthetic val$manager:Ljava/lang/Object;


# direct methods
.method constructor <init>(Ljava/lang/Object;)V
    .locals 0

    .line 44
    iput-object p1, p0, Lcom/android/romcompat/FodEvents$1;->val$manager:Ljava/lang/Object;

    invoke-direct {p0}, Landroid/content/BroadcastReceiver;-><init>()V

    return-void
.end method


# virtual methods
.method public onReceive(Landroid/content/Context;Landroid/content/Intent;)V
    .locals 2

    .line 47
    :try_start_0
    iget-object p1, p0, Lcom/android/romcompat/FodEvents$1;->val$manager:Ljava/lang/Object;

    const-string v0, "mMiuiGxzwIconView"

    invoke-static {p1, v0}, Lcom/android/romcompat/FodEvents;->access$000(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p1

    if-nez p1, :cond_0

    return-void

    .line 48
    :cond_0
    const-string v0, "com.sysuifpfix.action.FINGERPRINT_DOWN"

    invoke-virtual {p2}, Landroid/content/Intent;->getAction()Ljava/lang/String;

    move-result-object p2

    invoke-virtual {v0, p2}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p2

    .line 49
    invoke-static {}, Lcom/android/romcompat/FodEvents;->access$100()Ljava/util/Map;

    move-result-object v0

    invoke-static {p2}, Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;

    move-result-object v1

    invoke-interface {v0, p1, v1}, Ljava/util/Map;->put(Ljava/lang/Object;Ljava/lang/Object;)Ljava/lang/Object;

    invoke-static {p1}, Lcom/android/romcompat/FodEvents;->access$200(Ljava/lang/Object;)V

    .line 50
    const-string v0, "isCatchDownEvent"

    invoke-static {p2}, Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;

    move-result-object v1

    invoke-static {p1, v0, v1}, Lcom/android/romcompat/FodEvents;->access$300(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V

    .line 51
    const/4 p1, 0x0

    if-eqz p2, :cond_1

    .line 52
    sget-object p2, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    iget-object v0, p0, Lcom/android/romcompat/FodEvents$1;->val$manager:Ljava/lang/Object;

    const-string v1, "mShowed"

    invoke-static {v0, v1}, Lcom/android/romcompat/FodEvents;->access$000(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v0

    invoke-virtual {p2, v0}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result p2

    if-eqz p2, :cond_2

    iget-object p2, p0, Lcom/android/romcompat/FodEvents$1;->val$manager:Ljava/lang/Object;

    const-string v0, "onFpsPointerDown"

    new-array p1, p1, [Ljava/lang/Object;

    invoke-static {p2, v0, p1}, Lcom/android/romcompat/FodEvents;->access$400(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    goto :goto_0

    .line 53
    :cond_1
    iget-object p2, p0, Lcom/android/romcompat/FodEvents$1;->val$manager:Ljava/lang/Object;

    const-string v0, "onFpsPointerUp"

    new-array p1, p1, [Ljava/lang/Object;

    invoke-static {p2, v0, p1}, Lcom/android/romcompat/FodEvents;->access$400(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    .line 54
    :cond_2
    :goto_0
    goto :goto_1

    :catch_0
    move-exception p1

    const-string p2, "RomFod"

    const-string v0, "touch event"

    invoke-static {p2, v0, p1}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I

    .line 55
    :goto_1
    return-void
.end method
