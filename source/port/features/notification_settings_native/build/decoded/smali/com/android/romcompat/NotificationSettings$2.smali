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

    .line 67
    iput-object p1, p0, Lcom/android/romcompat/NotificationSettings$2;->val$channel:Landroid/app/NotificationChannel;

    iput-object p2, p0, Lcom/android/romcompat/NotificationSettings$2;->val$fragment:Ljava/lang/Object;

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

    .line 69
    iget-object v0, p0, Lcom/android/romcompat/NotificationSettings$2;->val$channel:Landroid/app/NotificationChannel;

    sget-object v1, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    invoke-virtual {v1, p1}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result p1

    invoke-virtual {v0, p1}, Landroid/app/NotificationChannel;->setShowBadge(Z)V

    .line 70
    iget-object p1, p0, Lcom/android/romcompat/NotificationSettings$2;->val$fragment:Ljava/lang/Object;

    iget-object v0, p0, Lcom/android/romcompat/NotificationSettings$2;->val$channel:Landroid/app/NotificationChannel;

    invoke-static {p1, v0}, Lcom/android/romcompat/NotificationSettings;->access$000(Ljava/lang/Object;Landroid/app/NotificationChannel;)Z

    move-result p1

    return p1
.end method
