.class Lcom/android/romcompat/NotificationSettings$1;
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
.field final synthetic val$channel:Landroid/app/NotificationChannel;

.field final synthetic val$fragment:Ljava/lang/Object;


# direct methods
.method constructor <init>(Landroid/app/NotificationChannel;Ljava/lang/Object;)V
    .locals 0
    .annotation system Ldalvik/annotation/Signature;
        value = {
            "()V"
        }
    .end annotation

    .line 59
    iput-object p1, p0, Lcom/android/romcompat/NotificationSettings$1;->val$channel:Landroid/app/NotificationChannel;

    iput-object p2, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public apply(Ljava/lang/Object;)Z
    .locals 2
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 61
    invoke-static {p1}, Ljava/lang/String;->valueOf(Ljava/lang/Object;)Ljava/lang/String;

    move-result-object p1

    invoke-static {p1}, Ljava/lang/Integer;->parseInt(Ljava/lang/String;)I

    move-result p1

    .line 62
    if-ltz p1, :cond_1

    const/4 v0, 0x5

    if-le p1, v0, :cond_0

    goto :goto_0

    .line 63
    :cond_0
    iget-object v0, p0, Lcom/android/romcompat/NotificationSettings$1;->val$channel:Landroid/app/NotificationChannel;

    invoke-virtual {v0, p1}, Landroid/app/NotificationChannel;->setImportance(I)V

    .line 64
    const-class p1, Landroid/app/NotificationChannel;

    sget-object v0, Ljava/lang/Integer;->TYPE:Ljava/lang/Class;

    filled-new-array {v0}, [Ljava/lang/Class;

    move-result-object v0

    const-string v1, "lockFields"

    invoke-virtual {p1, v1, v0}, Ljava/lang/Class;->getDeclaredMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;

    move-result-object p1

    iget-object v0, p0, Lcom/android/romcompat/NotificationSettings$1;->val$channel:Landroid/app/NotificationChannel;

    const/4 v1, 0x4

    invoke-static {v1}, Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;

    move-result-object v1

    filled-new-array {v1}, [Ljava/lang/Object;

    move-result-object v1

    invoke-virtual {p1, v0, v1}, Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 65
    iget-object p1, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    iget-object v0, p0, Lcom/android/romcompat/NotificationSettings$1;->val$channel:Landroid/app/NotificationChannel;

    invoke-static {p1, v0}, Lcom/android/romcompat/NotificationSettings;->access$000(Ljava/lang/Object;Landroid/app/NotificationChannel;)Z

    move-result p1

    return p1

    .line 62
    :cond_1
    :goto_0
    const/4 p1, 0x0

    return p1
.end method
