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
.field final synthetic val$fragment:Ljava/lang/Object;


# direct methods
.method constructor <init>(Ljava/lang/Object;)V
    .locals 0
    .annotation system Ldalvik/annotation/Signature;
        value = {
            "()V"
        }
    .end annotation

    .line 105
    iput-object p1, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public apply(Ljava/lang/Object;)Z
    .locals 7
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 107
    iget-object v0, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    const-string v1, "mChannel"

    const-class v2, Landroid/app/NotificationChannel;

    invoke-static {v0, v1, v2}, Lcom/android/romcompat/NotificationSettings;->access$000(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object v0

    check-cast v0, Landroid/app/NotificationChannel;

    .line 108
    const/4 v1, 0x0

    if-nez v0, :cond_0

    return v1

    .line 109
    :cond_0
    iget-object v2, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    const-string v3, "mImportance"

    invoke-static {v2, v3}, Lcom/android/romcompat/NotificationSettings;->access$100(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v2

    .line 110
    if-eqz v2, :cond_1

    sget-object v3, Ljava/lang/Boolean;->FALSE:Ljava/lang/Boolean;

    const-string v4, "isEnabled"

    new-array v5, v1, [Ljava/lang/Object;

    invoke-static {v2, v4, v5}, Lcom/android/romcompat/NotificationSettings;->access$200(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v2

    invoke-virtual {v3, v2}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-eqz v2, :cond_1

    return v1

    .line 111
    :cond_1
    invoke-virtual {v0}, Landroid/app/NotificationChannel;->getImportance()I

    move-result v2

    if-eqz v2, :cond_9

    sget-object v2, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    iget-object v3, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    const-string v4, "isChannelBlocked"

    filled-new-array {v0}, [Ljava/lang/Object;

    move-result-object v5

    invoke-static {v3, v4, v5}, Lcom/android/romcompat/NotificationSettings;->access$200(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v3

    invoke-virtual {v2, v3}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-eqz v2, :cond_2

    goto/16 :goto_2

    .line 112
    :cond_2
    invoke-static {p1}, Ljava/lang/String;->valueOf(Ljava/lang/Object;)Ljava/lang/String;

    move-result-object p1

    invoke-static {p1}, Ljava/lang/Integer;->parseInt(Ljava/lang/String;)I

    move-result p1

    .line 113
    if-ltz p1, :cond_8

    const/4 v2, 0x5

    if-le p1, v2, :cond_3

    goto/16 :goto_1

    .line 114
    :cond_3
    invoke-virtual {v0}, Landroid/app/NotificationChannel;->getImportance()I

    move-result v2

    const/4 v3, 0x1

    if-ne p1, v2, :cond_4

    return v3

    .line 115
    :cond_4
    sget-object v2, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    iget-object v4, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    const-string v5, "isChannelBlockable"

    filled-new-array {v0}, [Ljava/lang/Object;

    move-result-object v6

    invoke-static {v4, v5, v6}, Lcom/android/romcompat/NotificationSettings;->access$300(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v4

    invoke-virtual {v2, v4}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-nez v2, :cond_5

    invoke-virtual {v0}, Landroid/app/NotificationChannel;->getImportance()I

    move-result v2

    if-ge p1, v2, :cond_5

    return v1

    .line 116
    :cond_5
    invoke-virtual {v0, p1}, Landroid/app/NotificationChannel;->setImportance(I)V

    .line 117
    const-class v2, Landroid/app/NotificationChannel;

    sget-object v4, Ljava/lang/Integer;->TYPE:Ljava/lang/Class;

    filled-new-array {v4}, [Ljava/lang/Class;

    move-result-object v4

    const-string v5, "lockFields"

    invoke-virtual {v2, v5, v4}, Ljava/lang/Class;->getDeclaredMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;

    move-result-object v2

    const/4 v4, 0x4

    invoke-static {v4}, Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;

    move-result-object v4

    filled-new-array {v4}, [Ljava/lang/Object;

    move-result-object v4

    invoke-virtual {v2, v0, v4}, Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 118
    iget-object v2, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    invoke-static {v2, v0}, Lcom/android/romcompat/NotificationSettings;->access$400(Ljava/lang/Object;Landroid/app/NotificationChannel;)Z

    move-result v0

    .line 119
    if-lez p1, :cond_6

    .line 120
    iget-object v1, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    const-string v2, "mBackupImportance"

    invoke-static {p1}, Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;

    move-result-object p1

    invoke-static {v1, v2, p1}, Lcom/android/romcompat/NotificationSettings;->access$500(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V

    goto :goto_0

    .line 122
    :cond_6
    iget-object p1, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    const-string v2, "mBlock"

    invoke-static {p1, v2}, Lcom/android/romcompat/NotificationSettings;->access$100(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p1

    .line 123
    if-eqz p1, :cond_7

    invoke-static {v1}, Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;

    move-result-object v1

    filled-new-array {v1}, [Ljava/lang/Object;

    move-result-object v1

    const-string v2, "setChecked"

    invoke-static {p1, v2, v1}, Lcom/android/romcompat/NotificationSettings;->access$200(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 124
    :cond_7
    iget-object p1, p0, Lcom/android/romcompat/NotificationSettings$1;->val$fragment:Ljava/lang/Object;

    invoke-static {v3}, Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;

    move-result-object v1

    filled-new-array {v1}, [Ljava/lang/Object;

    move-result-object v1

    const-string v2, "updateDependents"

    invoke-static {p1, v2, v1}, Lcom/android/romcompat/NotificationSettings;->access$200(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 126
    :goto_0
    return v0

    .line 113
    :cond_8
    :goto_1
    return v1

    .line 111
    :cond_9
    :goto_2
    return v1
.end method
