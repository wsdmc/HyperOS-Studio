.class Lcom/android/romcompat/NotificationSettings$2;
.super Ljava/lang/Object;
.source "NotificationSettings.java"

# interfaces
.implements Lcom/android/romcompat/NotificationSettings$Change;


# annotations
.annotation system Ldalvik/annotation/EnclosingMethod;
    value = Lcom/android/romcompat/NotificationSettings;->channel(Ljava/lang/Object;)V
.end annotation

.annotation system Ldalvik/annotation/InnerClass;
    accessFlags = 0x0
    name = null
.end annotation


# instance fields
.field final synthetic val$fragment:Ljava/lang/Object;


# direct methods
.method constructor <init>(Ljava/lang/Object;)V
    .locals 0
    .annotation system Ldalvik/annotation/Signature;
        value = {
            "()V"
        }
    .end annotation

    .line 128
    iput-object p1, p0, Lcom/android/romcompat/NotificationSettings$2;->val$fragment:Ljava/lang/Object;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public apply(Ljava/lang/Object;)Z
    .locals 3
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 130
    iget-object v0, p0, Lcom/android/romcompat/NotificationSettings$2;->val$fragment:Ljava/lang/Object;

    const-string v1, "mChannel"

    const-class v2, Landroid/app/NotificationChannel;

    invoke-static {v0, v1, v2}, Lcom/android/romcompat/NotificationSettings;->access$000(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object v0

    check-cast v0, Landroid/app/NotificationChannel;

    .line 131
    if-nez v0, :cond_0

    const/4 p1, 0x0

    return p1

    .line 132
    :cond_0
    sget-object v1, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    invoke-virtual {v1, p1}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result p1

    .line 133
    invoke-virtual {v0}, Landroid/app/NotificationChannel;->canShowBadge()Z

    move-result v1

    if-ne p1, v1, :cond_1

    const/4 p1, 0x1

    return p1

    .line 134
    :cond_1
    invoke-virtual {v0, p1}, Landroid/app/NotificationChannel;->setShowBadge(Z)V

    .line 135
    iget-object p1, p0, Lcom/android/romcompat/NotificationSettings$2;->val$fragment:Ljava/lang/Object;

    invoke-static {p1, v0}, Lcom/android/romcompat/NotificationSettings;->access$400(Ljava/lang/Object;Landroid/app/NotificationChannel;)Z

    move-result p1

    return p1
.end method
