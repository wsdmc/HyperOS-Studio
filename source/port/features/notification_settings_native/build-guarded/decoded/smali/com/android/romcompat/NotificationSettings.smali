.class public final Lcom/android/romcompat/NotificationSettings;
.super Ljava/lang/Object;
.source "NotificationSettings.java"


# annotations
.annotation system Ldalvik/annotation/MemberClasses;
    value = {
        Lcom/android/romcompat/NotificationSettings$Change;
    }
.end annotation


# direct methods
.method public constructor <init>()V
    .locals 0

    .line 7
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method

.method static synthetic access$000(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Class;)Ljava/lang/Object;
    .locals 0
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 7
    invoke-static {p0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->getByNameOrUniqueType(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object p0

    return-object p0
.end method

.method static synthetic access$100(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;
    .locals 0

    .line 7
    invoke-static {p0, p1}, Lcom/android/romcompat/NotificationSettings;->getOptional(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p0

    return-object p0
.end method

.method static synthetic access$200(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    .locals 0

    .line 7
    invoke-static {p0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->callOptional(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0

    return-object p0
.end method

.method static synthetic access$300(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    .locals 0
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 7
    invoke-static {p0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0

    return-object p0
.end method

.method static synthetic access$400(Ljava/lang/Object;Landroid/app/NotificationChannel;)Z
    .locals 0
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 7
    invoke-static {p0, p1}, Lcom/android/romcompat/NotificationSettings;->persist(Ljava/lang/Object;Landroid/app/NotificationChannel;)Z

    move-result p0

    return p0
.end method

.method static synthetic access$500(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V
    .locals 0

    .line 7
    invoke-static {p0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->setOptional(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V

    return-void
.end method

.method private static bind(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;Lcom/android/romcompat/NotificationSettings$Change;)V
    .locals 2
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 151
    const-string v0, "findPreference"

    filled-new-array {p1}, [Ljava/lang/Object;

    move-result-object v1

    invoke-static {p0, v0, v1}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v0

    .line 152
    if-nez v0, :cond_0

    return-void

    .line 153
    :cond_0
    const-string v1, "importance"

    invoke-virtual {v1, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v1

    if-eqz v1, :cond_2

    .line 154
    const-string p1, "mImportance"

    invoke-static {p0, p1, v0}, Lcom/android/romcompat/NotificationSettings;->setOptional(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V

    .line 155
    check-cast p2, Landroid/app/NotificationChannel;

    invoke-static {v0, p0, p2}, Lcom/android/romcompat/NotificationSettings;->resolveImportanceIndex(Ljava/lang/Object;Ljava/lang/Object;Landroid/app/NotificationChannel;)I

    move-result p1

    .line 156
    if-ltz p1, :cond_1

    invoke-static {p1}, Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;

    move-result-object p1

    filled-new-array {p1}, [Ljava/lang/Object;

    move-result-object p1

    const-string p2, "setValueIndex"

    invoke-static {v0, p2, p1}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 157
    :cond_1
    goto :goto_1

    :cond_2
    const-string v1, "setting_badge"

    invoke-virtual {v1, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p1

    if-eqz p1, :cond_3

    const-string p1, "mBadge"

    goto :goto_0

    :cond_3
    const-string p1, "mAllowKeyguard"

    :goto_0
    invoke-static {p0, p1, v0}, Lcom/android/romcompat/NotificationSettings;->setOptional(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V

    const-string p1, "setChecked"

    filled-new-array {p2}, [Ljava/lang/Object;

    move-result-object p2

    invoke-static {v0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 158
    :goto_1
    invoke-virtual {p0}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object p0

    invoke-virtual {p0}, Ljava/lang/Class;->getClassLoader()Ljava/lang/ClassLoader;

    move-result-object p0

    .line 159
    const-string p1, "androidx.preference.Preference$OnPreferenceChangeListener"

    const/4 p2, 0x0

    invoke-static {p1, p2, p0}, Ljava/lang/Class;->forName(Ljava/lang/String;ZLjava/lang/ClassLoader;)Ljava/lang/Class;

    move-result-object p1

    .line 160
    filled-new-array {p1}, [Ljava/lang/Class;

    move-result-object p1

    new-instance p2, Lcom/android/romcompat/NotificationSettings$4;

    invoke-direct {p2, p3}, Lcom/android/romcompat/NotificationSettings$4;-><init>(Lcom/android/romcompat/NotificationSettings$Change;)V

    invoke-static {p0, p1, p2}, Ljava/lang/reflect/Proxy;->newProxyInstance(Ljava/lang/ClassLoader;[Ljava/lang/Class;Ljava/lang/reflect/InvocationHandler;)Ljava/lang/Object;

    move-result-object p0

    .line 171
    const-string p1, "setOnPreferenceChangeListener"

    filled-new-array {p0}, [Ljava/lang/Object;

    move-result-object p0

    invoke-static {v0, p1, p0}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 172
    return-void
.end method

.method private static varargs call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    .locals 7
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 9
    invoke-virtual {p0}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v0

    :goto_0
    if-eqz v0, :cond_2

    .line 10
    invoke-virtual {v0}, Ljava/lang/Class;->getDeclaredMethods()[Ljava/lang/reflect/Method;

    move-result-object v1

    array-length v2, v1

    const/4 v3, 0x0

    :goto_1
    if-ge v3, v2, :cond_1

    aget-object v4, v1, v3

    .line 11
    invoke-virtual {v4}, Ljava/lang/reflect/Method;->getName()Ljava/lang/String;

    move-result-object v5

    invoke-virtual {v5, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v5

    if-eqz v5, :cond_0

    invoke-virtual {v4}, Ljava/lang/reflect/Method;->getParameterTypes()[Ljava/lang/Class;

    move-result-object v5

    array-length v5, v5

    array-length v6, p2

    if-ne v5, v6, :cond_0

    .line 12
    const/4 v5, 0x1

    :try_start_0
    invoke-virtual {v4, v5}, Ljava/lang/reflect/Method;->setAccessible(Z)V

    invoke-virtual {v4, p0, p2}, Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0
    :try_end_0
    .catch Ljava/lang/IllegalArgumentException; {:try_start_0 .. :try_end_0} :catch_0

    return-object p0

    .line 13
    :catch_0
    move-exception v4

    .line 10
    :cond_0
    add-int/lit8 v3, v3, 0x1

    goto :goto_1

    .line 9
    :cond_1
    invoke-virtual {v0}, Ljava/lang/Class;->getSuperclass()Ljava/lang/Class;

    move-result-object v0

    goto :goto_0

    .line 15
    :cond_2
    new-instance p0, Ljava/lang/NoSuchMethodException;

    invoke-direct {p0, p1}, Ljava/lang/NoSuchMethodException;-><init>(Ljava/lang/String;)V

    throw p0
.end method

.method private static varargs callOptional(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    .locals 1

    .line 18
    const/4 v0, 0x0

    if-nez p0, :cond_0

    return-object v0

    .line 19
    :cond_0
    :try_start_0
    invoke-static {p0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    return-object p0

    :catch_0
    move-exception p0

    return-object v0
.end method

.method public static channel(Ljava/lang/Object;)V
    .locals 4

    .line 103
    :try_start_0
    const-string v0, "mChannel"

    const-class v1, Landroid/app/NotificationChannel;

    invoke-static {p0, v0, v1}, Lcom/android/romcompat/NotificationSettings;->getByNameOrUniqueType(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object v0

    check-cast v0, Landroid/app/NotificationChannel;

    .line 104
    if-eqz v0, :cond_2

    sget-object v1, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    const-string v2, "isChannelConfigurable"

    filled-new-array {v0}, [Ljava/lang/Object;

    move-result-object v3

    invoke-static {p0, v2, v3}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v2

    invoke-virtual {v1, v2}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result v1

    if-nez v1, :cond_0

    goto :goto_1

    .line 105
    :cond_0
    const-string v1, "importance"

    new-instance v2, Lcom/android/romcompat/NotificationSettings$1;

    invoke-direct {v2, p0}, Lcom/android/romcompat/NotificationSettings$1;-><init>(Ljava/lang/Object;)V

    invoke-static {p0, v1, v0, v2}, Lcom/android/romcompat/NotificationSettings;->bind(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;Lcom/android/romcompat/NotificationSettings$Change;)V

    .line 128
    const-string v1, "setting_badge"

    invoke-virtual {v0}, Landroid/app/NotificationChannel;->canShowBadge()Z

    move-result v2

    invoke-static {v2}, Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;

    move-result-object v2

    new-instance v3, Lcom/android/romcompat/NotificationSettings$2;

    invoke-direct {v3, p0}, Lcom/android/romcompat/NotificationSettings$2;-><init>(Ljava/lang/Object;)V

    invoke-static {p0, v1, v2, v3}, Lcom/android/romcompat/NotificationSettings;->bind(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;Lcom/android/romcompat/NotificationSettings$Change;)V

    .line 137
    const-string v1, "allow_keyguard"

    invoke-virtual {v0}, Landroid/app/NotificationChannel;->getLockscreenVisibility()I

    move-result v0

    const/4 v2, -0x1

    if-eq v0, v2, :cond_1

    const/4 v0, 0x1

    goto :goto_0

    :cond_1
    const/4 v0, 0x0

    :goto_0
    invoke-static {v0}, Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;

    move-result-object v0

    new-instance v2, Lcom/android/romcompat/NotificationSettings$3;

    invoke-direct {v2, p0}, Lcom/android/romcompat/NotificationSettings$3;-><init>(Ljava/lang/Object;)V

    invoke-static {p0, v1, v0, v2}, Lcom/android/romcompat/NotificationSettings;->bind(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;Lcom/android/romcompat/NotificationSettings$Change;)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    .line 147
    goto :goto_2

    .line 104
    :cond_2
    :goto_1
    return-void

    .line 147
    :catch_0
    move-exception p0

    const-string v0, "RomNotifications"

    const-string v1, "channel settings"

    invoke-static {v0, v1, p0}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I

    .line 148
    :goto_2
    return-void
.end method

.method private static get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;
    .locals 3
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 22
    invoke-virtual {p0}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v0

    :goto_0
    if-eqz v0, :cond_0

    .line 23
    :try_start_0
    invoke-virtual {v0, p1}, Ljava/lang/Class;->getDeclaredField(Ljava/lang/String;)Ljava/lang/reflect/Field;

    move-result-object v1

    const/4 v2, 0x1

    invoke-virtual {v1, v2}, Ljava/lang/reflect/Field;->setAccessible(Z)V

    invoke-virtual {v1, p0}, Ljava/lang/reflect/Field;->get(Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0
    :try_end_0
    .catch Ljava/lang/NoSuchFieldException; {:try_start_0 .. :try_end_0} :catch_0

    return-object p0

    .line 24
    :catch_0
    move-exception v1

    .line 22
    invoke-virtual {v0}, Ljava/lang/Class;->getSuperclass()Ljava/lang/Class;

    move-result-object v0

    goto :goto_0

    .line 25
    :cond_0
    new-instance p0, Ljava/lang/NoSuchFieldException;

    invoke-direct {p0, p1}, Ljava/lang/NoSuchFieldException;-><init>(Ljava/lang/String;)V

    throw p0
.end method

.method private static getByNameOrUniqueType(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Class;)Ljava/lang/Object;
    .locals 7
    .annotation system Ldalvik/annotation/Signature;
        value = {
            "(",
            "Ljava/lang/Object;",
            "Ljava/lang/String;",
            "Ljava/lang/Class<",
            "*>;)",
            "Ljava/lang/Object;"
        }
    .end annotation

    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 28
    :try_start_0
    invoke-static {p0, p1}, Lcom/android/romcompat/NotificationSettings;->get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p0
    :try_end_0
    .catch Ljava/lang/NoSuchFieldException; {:try_start_0 .. :try_end_0} :catch_0

    return-object p0

    :catch_0
    move-exception p1

    .line 29
    nop

    .line 30
    invoke-virtual {p0}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v0

    const/4 v1, 0x0

    :goto_0
    if-eqz v0, :cond_3

    .line 31
    invoke-virtual {v0}, Ljava/lang/Class;->getDeclaredFields()[Ljava/lang/reflect/Field;

    move-result-object v2

    array-length v3, v2

    const/4 v4, 0x0

    :goto_1
    if-ge v4, v3, :cond_2

    aget-object v5, v2, v4

    .line 32
    invoke-virtual {v5}, Ljava/lang/reflect/Field;->getType()Ljava/lang/Class;

    move-result-object v6

    invoke-virtual {p2, v6}, Ljava/lang/Class;->isAssignableFrom(Ljava/lang/Class;)Z

    move-result v6

    if-eqz v6, :cond_1

    .line 33
    if-nez v1, :cond_0

    .line 34
    move-object v1, v5

    goto :goto_2

    .line 33
    :cond_0
    throw p1

    .line 31
    :cond_1
    :goto_2
    add-int/lit8 v4, v4, 0x1

    goto :goto_1

    .line 30
    :cond_2
    invoke-virtual {v0}, Ljava/lang/Class;->getSuperclass()Ljava/lang/Class;

    move-result-object v0

    goto :goto_0

    .line 36
    :cond_3
    if-eqz v1, :cond_4

    .line 37
    const/4 p1, 0x1

    invoke-virtual {v1, p1}, Ljava/lang/reflect/Field;->setAccessible(Z)V

    .line 38
    invoke-virtual {v1, p0}, Ljava/lang/reflect/Field;->get(Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0

    return-object p0

    .line 36
    :cond_4
    throw p1
.end method

.method private static getOptional(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;
    .locals 1

    .line 42
    const/4 v0, 0x0

    if-nez p0, :cond_0

    return-object v0

    .line 43
    :cond_0
    :try_start_0
    invoke-static {p0, p1}, Lcom/android/romcompat/NotificationSettings;->get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p0
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    return-object p0

    :catch_0
    move-exception p0

    return-object v0
.end method

.method public static iconCount(Ljava/lang/Object;)V
    .locals 12

    .line 67
    const-string v0, "mShowNotificationEntries"

    :try_start_0
    const-string v1, "mShowNotificationIconCount"

    invoke-static {p0, v1}, Lcom/android/romcompat/NotificationSettings;->get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v1

    .line 68
    if-nez v1, :cond_0

    return-void

    .line 69
    :cond_0
    const-string v2, "getContext"

    const/4 v3, 0x0

    new-array v4, v3, [Ljava/lang/Object;

    invoke-static {p0, v2, v4}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v2

    check-cast v2, Landroid/content/Context;

    .line 70
    invoke-static {p0, v0}, Lcom/android/romcompat/NotificationSettings;->get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v4

    check-cast v4, [Ljava/lang/String;

    .line 71
    const/4 v5, 0x7

    new-array v6, v5, [Ljava/lang/String;

    new-array v7, v5, [Ljava/lang/String;

    .line 72
    invoke-virtual {v2}, Landroid/content/Context;->getResources()Landroid/content/res/Resources;

    move-result-object v8

    const-string v9, "display_notification_icon_3"

    const-string v10, "string"

    invoke-virtual {v2}, Landroid/content/Context;->getPackageName()Ljava/lang/String;

    move-result-object v11

    invoke-virtual {v8, v9, v10, v11}, Landroid/content/res/Resources;->getIdentifier(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)I

    move-result v8

    .line 73
    move v9, v3

    :goto_0
    if-ge v9, v5, :cond_3

    .line 74
    invoke-static {v9}, Ljava/lang/Integer;->toString(I)Ljava/lang/String;

    move-result-object v10

    aput-object v10, v7, v9

    .line 75
    if-nez v9, :cond_1

    if-eqz v4, :cond_1

    array-length v10, v4

    if-lez v10, :cond_1

    aget-object v10, v4, v3

    goto :goto_1

    .line 76
    :cond_1
    if-eqz v8, :cond_2

    invoke-static {v9}, Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;

    move-result-object v10

    filled-new-array {v10}, [Ljava/lang/Object;

    move-result-object v10

    invoke-virtual {v2, v8, v10}, Landroid/content/Context;->getString(I[Ljava/lang/Object;)Ljava/lang/String;

    move-result-object v10

    goto :goto_1

    :cond_2
    aget-object v10, v7, v9

    :goto_1
    aput-object v10, v6, v9

    .line 73
    add-int/lit8 v9, v9, 0x1

    goto :goto_0

    .line 78
    :cond_3
    invoke-static {p0, v0, v6}, Lcom/android/romcompat/NotificationSettings;->set(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V

    .line 79
    const-string v0, "setEntries"

    filled-new-array {v6}, [Ljava/lang/Object;

    move-result-object v2

    invoke-static {v1, v0, v2}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 80
    const-string v0, "setEntryValues"

    filled-new-array {v7}, [Ljava/lang/Object;

    move-result-object v2

    invoke-static {v1, v0, v2}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 81
    const-string v0, "updateShowNotificationIconCount"

    new-array v1, v3, [Ljava/lang/Object;

    invoke-static {p0, v0, v1}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    .line 82
    goto :goto_2

    :catch_0
    move-exception p0

    const-string v0, "RomNotifications"

    const-string v1, "icon count"

    invoke-static {v0, v1, p0}, Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I

    .line 83
    :goto_2
    return-void
.end method

.method private static persist(Ljava/lang/Object;Landroid/app/NotificationChannel;)Z
    .locals 3
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 174
    const-string v0, "mBackend"

    invoke-static {p0, v0}, Lcom/android/romcompat/NotificationSettings;->get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v0

    .line 175
    const-string v1, "mPkg"

    invoke-static {p0, v1}, Lcom/android/romcompat/NotificationSettings;->get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v1

    const-string v2, "mUid"

    invoke-static {p0, v2}, Lcom/android/romcompat/NotificationSettings;->get(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p0

    filled-new-array {v1, p0, p1}, [Ljava/lang/Object;

    move-result-object p0

    const-string p1, "updateChannel"

    invoke-static {v0, p1, p0}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    .line 176
    const/4 p0, 0x1

    return p0
.end method

.method private static resolveImportanceIndex(Ljava/lang/Object;Ljava/lang/Object;Landroid/app/NotificationChannel;)I
    .locals 9
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 85
    invoke-virtual {p2}, Landroid/app/NotificationChannel;->getImportance()I

    move-result p2

    .line 86
    const/4 v0, 0x2

    const/4 v1, 0x0

    if-gtz p2, :cond_2

    .line 87
    const-string p2, "mBackupImportance"

    invoke-static {p1, p2}, Lcom/android/romcompat/NotificationSettings;->getOptional(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p1

    .line 88
    instance-of p2, p1, Ljava/lang/Number;

    if-eqz p2, :cond_0

    check-cast p1, Ljava/lang/Number;

    invoke-virtual {p1}, Ljava/lang/Number;->intValue()I

    move-result p1

    goto :goto_0

    :cond_0
    move p1, v1

    .line 89
    :goto_0
    if-lez p1, :cond_1

    move p2, p1

    goto :goto_1

    :cond_1
    move p2, v0

    .line 91
    :cond_2
    :goto_1
    invoke-static {p2}, Ljava/lang/Integer;->toString(I)Ljava/lang/String;

    move-result-object p1

    filled-new-array {p1}, [Ljava/lang/Object;

    move-result-object p1

    const-string v2, "findIndexOfValue"

    invoke-static {p0, v2, p1}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p1

    check-cast p1, Ljava/lang/Number;

    invoke-virtual {p1}, Ljava/lang/Number;->intValue()I

    move-result p1

    .line 92
    if-ltz p1, :cond_3

    return p1

    .line 93
    :cond_3
    const-string p1, "1"

    const/4 v3, 0x3

    const-string v4, "4"

    const-string v5, "3"

    const-string v6, "2"

    const/4 v7, 0x1

    const/4 v8, 0x4

    if-lt p2, v8, :cond_4

    new-array p2, v8, [Ljava/lang/String;

    aput-object v4, p2, v1

    aput-object v5, p2, v7

    aput-object v6, p2, v0

    aput-object p1, p2, v3

    goto :goto_2

    :cond_4
    new-array p2, v8, [Ljava/lang/String;

    aput-object v6, p2, v1

    aput-object v5, p2, v7

    aput-object v4, p2, v0

    aput-object p1, p2, v3

    .line 94
    :goto_2
    array-length p1, p2

    move v0, v1

    :goto_3
    if-ge v0, p1, :cond_6

    aget-object v3, p2, v0

    .line 95
    filled-new-array {v3}, [Ljava/lang/Object;

    move-result-object v3

    invoke-static {p0, v2, v3}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v3

    check-cast v3, Ljava/lang/Number;

    invoke-virtual {v3}, Ljava/lang/Number;->intValue()I

    move-result v3

    .line 96
    if-ltz v3, :cond_5

    return v3

    .line 94
    :cond_5
    add-int/lit8 v0, v0, 0x1

    goto :goto_3

    .line 98
    :cond_6
    const-string p1, "getEntryValues"

    new-array p2, v1, [Ljava/lang/Object;

    invoke-static {p0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->callOptional(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0

    .line 99
    instance-of p1, p0, [Ljava/lang/CharSequence;

    if-eqz p1, :cond_7

    check-cast p0, [Ljava/lang/CharSequence;

    array-length p0, p0

    if-lez p0, :cond_7

    goto :goto_4

    :cond_7
    const/4 v1, -0x1

    :goto_4
    return v1
.end method

.method private static set(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V
    .locals 3
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/Exception;
        }
    .end annotation

    .line 46
    invoke-virtual {p0}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v0

    :goto_0
    if-eqz v0, :cond_0

    .line 47
    :try_start_0
    invoke-virtual {v0, p1}, Ljava/lang/Class;->getDeclaredField(Ljava/lang/String;)Ljava/lang/reflect/Field;

    move-result-object v1

    const/4 v2, 0x1

    invoke-virtual {v1, v2}, Ljava/lang/reflect/Field;->setAccessible(Z)V

    invoke-virtual {v1, p0, p2}, Ljava/lang/reflect/Field;->set(Ljava/lang/Object;Ljava/lang/Object;)V
    :try_end_0
    .catch Ljava/lang/NoSuchFieldException; {:try_start_0 .. :try_end_0} :catch_0

    return-void

    .line 48
    :catch_0
    move-exception v1

    .line 46
    invoke-virtual {v0}, Ljava/lang/Class;->getSuperclass()Ljava/lang/Class;

    move-result-object v0

    goto :goto_0

    .line 49
    :cond_0
    new-instance p0, Ljava/lang/NoSuchFieldException;

    invoke-direct {p0, p1}, Ljava/lang/NoSuchFieldException;-><init>(Ljava/lang/String;)V

    throw p0
.end method

.method private static setOptional(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V
    .locals 0

    .line 52
    if-nez p0, :cond_0

    return-void

    .line 53
    :cond_0
    :try_start_0
    invoke-static {p0, p1, p2}, Lcom/android/romcompat/NotificationSettings;->set(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Object;)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    goto :goto_0

    :catch_0
    move-exception p0

    .line 54
    :goto_0
    return-void
.end method

.method public static visible(Ljava/lang/Object;Ljava/lang/Object;Z)Z
    .locals 5

    .line 56
    const-string v0, "importance"

    if-nez p1, :cond_0

    return p2

    .line 58
    :cond_0
    :try_start_0
    const-string v1, "mChannel"

    const-class v2, Landroid/app/NotificationChannel;

    invoke-static {p0, v1, v2}, Lcom/android/romcompat/NotificationSettings;->getByNameOrUniqueType(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Class;)Ljava/lang/Object;

    move-result-object v1

    check-cast v1, Landroid/app/NotificationChannel;

    .line 59
    if-eqz v1, :cond_5

    sget-object v2, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    const-string v3, "isChannelConfigurable"

    filled-new-array {v1}, [Ljava/lang/Object;

    move-result-object v4

    invoke-static {p0, v3, v4}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v3

    invoke-virtual {v2, v3}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-nez v2, :cond_1

    goto :goto_0

    .line 60
    :cond_1
    const-string v2, "getKey"

    const/4 v3, 0x0

    new-array v4, v3, [Ljava/lang/Object;

    invoke-static {p1, v2, v4}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p1

    check-cast p1, Ljava/lang/String;

    .line 61
    invoke-virtual {v0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v2

    if-eqz v2, :cond_2

    sget-object v2, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;

    const-string v4, "isChannelBlockable"

    filled-new-array {v1}, [Ljava/lang/Object;

    move-result-object v1

    invoke-static {p0, v4, v1}, Lcom/android/romcompat/NotificationSettings;->call(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p0

    invoke-virtual {v2, p0}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result p0

    if-nez p0, :cond_2

    return p2

    .line 62
    :cond_2
    if-nez p2, :cond_3

    invoke-virtual {v0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p0

    if-nez p0, :cond_3

    const-string p0, "badge"

    invoke-virtual {p0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p0

    if-nez p0, :cond_3

    const-string p0, "setting_badge"

    invoke-virtual {p0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p0

    if-nez p0, :cond_3

    const-string p0, "allow_keyguard"

    invoke-virtual {p0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p0
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    if-eqz p0, :cond_4

    :cond_3
    const/4 v3, 0x1

    :cond_4
    return v3

    .line 59
    :cond_5
    :goto_0
    return p2

    .line 63
    :catch_0
    move-exception p0

    return p2
.end method
