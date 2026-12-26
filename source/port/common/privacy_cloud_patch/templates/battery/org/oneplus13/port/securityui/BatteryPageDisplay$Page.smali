.class final Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;
.super Ljava/lang/Object;
.source "BatteryPageDisplay.java"

# interfaces
.implements Ljava/lang/Runnable;


# annotations
.annotation system Ldalvik/annotation/EnclosingClass;
    value = Lorg/oneplus13/port/securityui/BatteryPageDisplay;
.end annotation

.annotation system Ldalvik/annotation/InnerClass;
    accessFlags = 0x1a
    name = "Page"
.end annotation


# instance fields
.field private final add:Ljava/lang/reflect/Method;

.field private final category:Ljava/lang/Object;

.field private final constructor:Ljava/lang/reflect/Constructor;
    .annotation system Ldalvik/annotation/Signature;
        value = {
            "Ljava/lang/reflect/Constructor<",
            "*>;"
        }
    .end annotation
.end field

.field private final context:Landroid/content/Context;

.field private final current:Ljava/lang/Object;

.field private final cycle:Ljava/lang/Object;

.field private final design:Ljava/lang/Object;

.field private final firstUse:Ljava/lang/Object;

.field private final fragment:Ljava/lang/ref/WeakReference;
    .annotation system Ldalvik/annotation/Signature;
        value = {
            "Ljava/lang/ref/WeakReference<",
            "Ljava/lang/Object;",
            ">;"
        }
    .end annotation
.end field

.field private final full:Ljava/lang/Object;

.field private final main:Landroid/os/Handler;

.field private final power:Ljava/lang/Object;

.field private final production:Ljava/lang/Object;

.field private final remaining:Ljava/lang/Object;

.field private volatile running:Z

.field private final temperature:Ljava/lang/Object;

.field private thread:Landroid/os/HandlerThread;

.field private final voltage:Ljava/lang/Object;

.field private worker:Landroid/os/Handler;


# direct methods
.method constructor <init>(Ljava/lang/Object;)V
    .locals 10
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/ReflectiveOperationException;
        }
    .end annotation

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    new-instance v0, Landroid/os/Handler;

    invoke-static {}, Landroid/os/Looper;->getMainLooper()Landroid/os/Looper;

    move-result-object v1

    invoke-direct {v0, v1}, Landroid/os/Handler;-><init>(Landroid/os/Looper;)V

    iput-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->main:Landroid/os/Handler;

    new-instance v0, Ljava/lang/ref/WeakReference;

    invoke-direct {v0, p1}, Ljava/lang/ref/WeakReference;-><init>(Ljava/lang/Object;)V

    iput-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->fragment:Ljava/lang/ref/WeakReference;

    const/4 v0, 0x0

    new-array v1, v0, [Ljava/lang/Class;

    new-array v2, v0, [Ljava/lang/Object;

    const-string v3, "getContext"

    invoke-static {p1, v3, v1, v2}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$000(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Class;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v1

    check-cast v1, Landroid/content/Context;

    iput-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->context:Landroid/content/Context;

    const-string v1, "preference_key_category_battery_info"

    invoke-static {p1, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$100(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v1

    iput-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->category:Ljava/lang/Object;

    iget-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->context:Landroid/content/Context;

    if-eqz v1, :cond_4

    iget-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->category:Ljava/lang/Object;

    if-eqz v1, :cond_4

    invoke-virtual {p1}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/Class;->getClassLoader()Ljava/lang/ClassLoader;

    move-result-object v1

    const-string v2, "MIO_REVIEW_TEXT_PREFERENCE"

    invoke-static {v2, v0, v1}, Ljava/lang/Class;->forName(Ljava/lang/String;ZLjava/lang/ClassLoader;)Ljava/lang/Class;

    move-result-object v1

    const/4 v2, 0x1

    new-array v3, v2, [Ljava/lang/Class;

    const-class v4, Landroid/content/Context;

    aput-object v4, v3, v0

    invoke-virtual {v1, v3}, Ljava/lang/Class;->getConstructor([Ljava/lang/Class;)Ljava/lang/reflect/Constructor;

    move-result-object v3

    iput-object v3, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->constructor:Ljava/lang/reflect/Constructor;

    nop

    iget-object v3, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->category:Ljava/lang/Object;

    invoke-virtual {v3}, Ljava/lang/Object;->getClass()Ljava/lang/Class;

    move-result-object v3

    invoke-virtual {v3}, Ljava/lang/Class;->getMethods()[Ljava/lang/reflect/Method;

    move-result-object v3

    array-length v4, v3

    const/4 v5, 0x0

    move v6, v0

    :goto_0
    const-string v7, "addPreference"

    if-ge v6, v4, :cond_2

    aget-object v8, v3, v6

    invoke-virtual {v8}, Ljava/lang/reflect/Method;->getName()Ljava/lang/String;

    move-result-object v9

    invoke-virtual {v9, v7}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v7

    if-eqz v7, :cond_1

    invoke-virtual {v8}, Ljava/lang/reflect/Method;->getParameterTypes()[Ljava/lang/Class;

    move-result-object v7

    array-length v7, v7

    if-ne v7, v2, :cond_1

    invoke-virtual {v8}, Ljava/lang/reflect/Method;->getParameterTypes()[Ljava/lang/Class;

    move-result-object v7

    aget-object v7, v7, v0

    invoke-virtual {v7, v1}, Ljava/lang/Class;->isAssignableFrom(Ljava/lang/Class;)Z

    move-result v7

    if-eqz v7, :cond_1

    if-nez v5, :cond_0

    move-object v5, v8

    goto :goto_1

    :cond_0
    new-instance p1, Ljava/lang/IllegalStateException;

    const-string v0, "Ambiguous Preference API"

    invoke-direct {p1, v0}, Ljava/lang/IllegalStateException;-><init>(Ljava/lang/String;)V

    throw p1

    :cond_1
    :goto_1
    add-int/lit8 v6, v6, 0x1

    goto :goto_0

    :cond_2
    if-eqz v5, :cond_3

    iput-object v5, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->add:Ljava/lang/reflect/Method;

    const-string v0, "reference_battery_health"

    invoke-static {p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$100(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v0

    invoke-static {v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$200(Ljava/lang/Object;)V

    const-string v0, "reference_toady_charge_time"

    invoke-static {p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$100(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object p1

    invoke-static {p1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$200(Ljava/lang/Object;)V

    const-string p1, "\u7535\u6c60\u6e29\u5ea6"

    const/16 v0, 0x384

    const-string v1, "reference_current_temp"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->temperature:Ljava/lang/Object;

    const-string p1, "\u7535\u6c60\u5faa\u73af\u6b21\u6570"

    const/16 v0, 0x385

    const-string v1, "reference_cycle_count"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->cycle:Ljava/lang/Object;

    const-string p1, "\u7535\u6c60\u751f\u4ea7\u65e5\u671f"

    const/16 v0, 0x386

    const-string v1, "reference_production_date"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->production:Ljava/lang/Object;

    const-string p1, "\u9996\u6b21\u4f7f\u7528\u65e5\u671f"

    const/16 v0, 0x387

    const-string v1, "reference_first_use_date"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->firstUse:Ljava/lang/Object;

    const-string p1, "\u7535\u6c60\u8bbe\u8ba1\u5bb9\u91cf"

    const/16 v0, 0x388

    const-string v1, "mio_battery_design_capacity"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->design:Ljava/lang/Object;

    const-string p1, "\u7535\u6c60\u5145\u6ee1\u5bb9\u91cf"

    const/16 v0, 0x389

    const-string v1, "mio_battery_full_capacity"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->full:Ljava/lang/Object;

    const-string p1, "\u7535\u6c60\u529f\u7387\uff08\u5f53\u524d\u529f\u8017\uff09"

    const/16 v0, 0x38a

    const-string v1, "mio_current_battery_power"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->power:Ljava/lang/Object;

    const-string p1, "\u5f53\u524d\u7535\u538b / \u5173\u673a\u7535\u538b"

    const/16 v0, 0x38b

    const-string v1, "mio_voltage_shutdown"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->voltage:Ljava/lang/Object;

    const-string p1, "\u5f53\u524d\u7535\u6d41"

    const/16 v0, 0x38c

    const-string v1, "mio_battery_current"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->current:Ljava/lang/Object;

    const-string p1, "\u5f53\u524d\u5bb9\u91cf"

    const/16 v0, 0x38d

    const-string v1, "mio_battery_remaining"

    invoke-direct {p0, v1, p1, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;

    move-result-object p1

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->remaining:Ljava/lang/Object;

    return-void

    :cond_3
    new-instance p1, Ljava/lang/NoSuchMethodException;

    invoke-direct {p1, v7}, Ljava/lang/NoSuchMethodException;-><init>(Ljava/lang/String;)V

    throw p1

    :cond_4
    new-instance p1, Ljava/lang/IllegalStateException;

    const-string v0, "Page detached"

    invoke-direct {p1, v0}, Ljava/lang/IllegalStateException;-><init>(Ljava/lang/String;)V

    throw p1
.end method

.method static synthetic access$400(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;)Z
    .locals 0

    iget-boolean p0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->running:Z

    return p0
.end method

.method static synthetic access$500(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;)V
    .locals 0

    invoke-direct {p0, p1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->render(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;)V

    return-void
.end method

.method private ensure(Ljava/lang/String;Ljava/lang/String;I)Ljava/lang/Object;
    .locals 5
    .annotation system Ldalvik/annotation/Throws;
        value = {
            Ljava/lang/ReflectiveOperationException;
        }
    .end annotation

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->fragment:Ljava/lang/ref/WeakReference;

    invoke-virtual {v0}, Ljava/lang/ref/WeakReference;->get()Ljava/lang/Object;

    move-result-object v0

    if-eqz v0, :cond_2

    invoke-static {v0, p1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$100(Ljava/lang/Object;Ljava/lang/String;)Ljava/lang/Object;

    move-result-object v0

    const/4 v1, 0x0

    const/4 v2, 0x1

    if-nez v0, :cond_1

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->constructor:Ljava/lang/reflect/Constructor;

    iget-object v3, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->context:Landroid/content/Context;

    filled-new-array {v3}, [Ljava/lang/Object;

    move-result-object v3

    invoke-virtual {v0, v3}, Ljava/lang/reflect/Constructor;->newInstance([Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object v0

    new-array v3, v2, [Ljava/lang/Class;

    const-class v4, Ljava/lang/String;

    aput-object v4, v3, v1

    filled-new-array {p1}, [Ljava/lang/Object;

    move-result-object p1

    const-string v4, "setKey"

    invoke-static {v0, v4, v3, p1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$000(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Class;[Ljava/lang/Object;)Ljava/lang/Object;

    new-array p1, v2, [Ljava/lang/Class;

    sget-object v3, Ljava/lang/Integer;->TYPE:Ljava/lang/Class;

    aput-object v3, p1, v1

    invoke-static {p3}, Ljava/lang/Integer;->valueOf(I)Ljava/lang/Integer;

    move-result-object p3

    filled-new-array {p3}, [Ljava/lang/Object;

    move-result-object p3

    const-string v3, "setOrder"

    invoke-static {v0, v3, p1, p3}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$000(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Class;[Ljava/lang/Object;)Ljava/lang/Object;

    iget-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->add:Ljava/lang/reflect/Method;

    iget-object p3, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->category:Ljava/lang/Object;

    filled-new-array {v0}, [Ljava/lang/Object;

    move-result-object v3

    invoke-virtual {p1, p3, v3}, Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;

    move-result-object p1

    sget-object p3, Ljava/lang/Boolean;->FALSE:Ljava/lang/Boolean;

    invoke-virtual {p3, p1}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z

    move-result p1

    if-nez p1, :cond_0

    goto :goto_0

    :cond_0
    new-instance p1, Ljava/lang/IllegalStateException;

    const-string p2, "Row not added"

    invoke-direct {p1, p2}, Ljava/lang/IllegalStateException;-><init>(Ljava/lang/String;)V

    throw p1

    :cond_1
    :goto_0
    new-array p1, v2, [Ljava/lang/Class;

    const-class p3, Ljava/lang/CharSequence;

    aput-object p3, p1, v1

    filled-new-array {p2}, [Ljava/lang/Object;

    move-result-object p2

    const-string p3, "setTitle"

    invoke-static {v0, p3, p1, p2}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$000(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Class;[Ljava/lang/Object;)Ljava/lang/Object;

    invoke-static {v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$200(Ljava/lang/Object;)V

    const-string p1, "--"

    invoke-static {v0, p1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    return-object v0

    :cond_2
    new-instance p1, Ljava/lang/IllegalStateException;

    const-string p2, "Page detached"

    invoke-direct {p1, p2}, Ljava/lang/IllegalStateException;-><init>(Ljava/lang/String;)V

    throw p1
.end method

.method private static optional(Ljava/lang/Object;Ljava/lang/String;)V
    .locals 5

    :try_start_0
    const-string v0, "setVisible"

    const/4 v1, 0x1

    new-array v2, v1, [Ljava/lang/Class;

    sget-object v3, Ljava/lang/Boolean;->TYPE:Ljava/lang/Class;

    const/4 v4, 0x0

    aput-object v3, v2, v4

    if-eqz p1, :cond_0

    goto :goto_0

    :cond_0
    move v1, v4

    :goto_0
    invoke-static {v1}, Ljava/lang/Boolean;->valueOf(Z)Ljava/lang/Boolean;

    move-result-object v1

    filled-new-array {v1}, [Ljava/lang/Object;

    move-result-object v1

    invoke-static {p0, v0, v2, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$000(Ljava/lang/Object;Ljava/lang/String;[Ljava/lang/Class;[Ljava/lang/Object;)Ljava/lang/Object;
    :try_end_0
    .catch Ljava/lang/ReflectiveOperationException; {:try_start_0 .. :try_end_0} :catch_1
    .catch Ljava/lang/RuntimeException; {:try_start_0 .. :try_end_0} :catch_0

    goto :goto_1

    :catch_0
    move-exception v0

    goto :goto_1

    :catch_1
    move-exception v0

    :goto_1
    nop

    if-eqz p1, :cond_1

    invoke-static {p0, p1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    :cond_1
    return-void
.end method

.method private render(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;)V
    .locals 7

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->temperature:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->temperature:Ljava/lang/Long;

    const-string v2, "--"

    if-nez v1, :cond_0

    move-object v1, v2

    goto :goto_0

    :cond_0
    invoke-static {}, Ljava/util/Locale;->getDefault()Ljava/util/Locale;

    move-result-object v1

    iget-object v3, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->temperature:Ljava/lang/Long;

    invoke-virtual {v3}, Ljava/lang/Long;->longValue()J

    move-result-wide v3

    long-to-double v3, v3

    const-wide/high16 v5, 0x4024000000000000L    # 10.0

    div-double/2addr v3, v5

    invoke-static {v3, v4}, Ljava/lang/Double;->valueOf(D)Ljava/lang/Double;

    move-result-object v3

    filled-new-array {v3}, [Ljava/lang/Object;

    move-result-object v3

    const-string v4, "%.1f \u2103"

    invoke-static {v1, v4, v3}, Ljava/lang/String;->format(Ljava/util/Locale;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/String;

    move-result-object v1

    :goto_0
    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->cycle:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->cycles:Ljava/lang/Long;

    const-string v3, " \u6b21"

    invoke-static {v1, v3}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$600(Ljava/lang/Long;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v1

    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->production:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->production:Ljava/lang/String;

    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->optional(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->firstUse:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->firstUse:Ljava/lang/String;

    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->optional(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->design:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->design:Ljava/lang/Long;

    const-string v3, " mAh"

    invoke-static {v1, v3}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$600(Ljava/lang/Long;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v1

    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->full:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->full:Ljava/lang/Long;

    invoke-static {v1, v3}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$600(Ljava/lang/Long;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v1

    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->power:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->power:Ljava/lang/Double;

    if-nez v1, :cond_1

    move-object v1, v2

    goto :goto_1

    :cond_1
    invoke-static {}, Ljava/util/Locale;->getDefault()Ljava/util/Locale;

    move-result-object v1

    iget-object v4, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->power:Ljava/lang/Double;

    filled-new-array {v4}, [Ljava/lang/Object;

    move-result-object v4

    const-string v5, "%+.2f W"

    invoke-static {v1, v5, v4}, Ljava/lang/String;->format(Ljava/util/Locale;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/String;

    move-result-object v1

    :goto_1
    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->voltage:Ljava/lang/Object;

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    iget-object v4, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->voltage:Ljava/lang/Long;

    const-string v5, ""

    invoke-static {v4, v5}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$600(Ljava/lang/Long;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v4

    invoke-virtual {v1, v4}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v4, " / "

    invoke-virtual {v1, v4}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    iget-object v4, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->shutdown:Ljava/lang/Long;

    invoke-static {v4, v5}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$600(Ljava/lang/Long;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v4

    invoke-virtual {v1, v4}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v4, " mV"

    invoke-virtual {v1, v4}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->current:Ljava/lang/Object;

    iget-object v1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    if-nez v1, :cond_2

    goto :goto_2

    :cond_2
    invoke-static {}, Ljava/util/Locale;->getDefault()Ljava/util/Locale;

    move-result-object v1

    iget-object v2, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    filled-new-array {v2}, [Ljava/lang/Object;

    move-result-object v2

    const-string v4, "%+d mA"

    invoke-static {v1, v4, v2}, Ljava/lang/String;->format(Ljava/util/Locale;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/String;

    move-result-object v2

    :goto_2
    invoke-static {v0, v2}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->remaining:Ljava/lang/Object;

    iget-object p1, p1, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    invoke-static {p1, v3}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$600(Ljava/lang/Long;Ljava/lang/String;)Ljava/lang/String;

    move-result-object p1

    invoke-static {v0, p1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$300(Ljava/lang/Object;Ljava/lang/String;)V

    return-void
.end method


# virtual methods
.method public run()V
    .locals 3

    iget-boolean v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->running:Z

    if-nez v0, :cond_0

    return-void

    :cond_0
    :try_start_0
    invoke-static {}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->read()Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;

    move-result-object v0
    :try_end_0
    .catch Ljava/lang/RuntimeException; {:try_start_0 .. :try_end_0} :catch_0

    nop

    iget-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->main:Landroid/os/Handler;

    new-instance v2, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;

    invoke-direct {v2, p0, v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;-><init>(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;)V

    invoke-virtual {v1, v2}, Landroid/os/Handler;->post(Ljava/lang/Runnable;)Z

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->worker:Landroid/os/Handler;

    iget-boolean v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->running:Z

    if-eqz v1, :cond_1

    if-eqz v0, :cond_1

    const-wide/16 v1, 0x3e8

    invoke-virtual {v0, p0, v1, v2}, Landroid/os/Handler;->postDelayed(Ljava/lang/Runnable;J)Z

    :cond_1
    return-void

    :catch_0
    move-exception v0

    invoke-virtual {p0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->stop()V

    return-void
.end method

.method start()V
    .locals 2

    const/4 v0, 0x1

    iput-boolean v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->running:Z

    new-instance v0, Landroid/os/HandlerThread;

    const-string v1, "MioBatteryDisplay"

    invoke-direct {v0, v1}, Landroid/os/HandlerThread;-><init>(Ljava/lang/String;)V

    iput-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->thread:Landroid/os/HandlerThread;

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->thread:Landroid/os/HandlerThread;

    invoke-virtual {v0}, Landroid/os/HandlerThread;->start()V

    new-instance v0, Landroid/os/Handler;

    iget-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->thread:Landroid/os/HandlerThread;

    invoke-virtual {v1}, Landroid/os/HandlerThread;->getLooper()Landroid/os/Looper;

    move-result-object v1

    invoke-direct {v0, v1}, Landroid/os/Handler;-><init>(Landroid/os/Looper;)V

    iput-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->worker:Landroid/os/Handler;

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->worker:Landroid/os/Handler;

    invoke-virtual {v0, p0}, Landroid/os/Handler;->post(Ljava/lang/Runnable;)Z

    return-void
.end method

.method stop()V
    .locals 2

    const/4 v0, 0x0

    iput-boolean v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->running:Z

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->main:Landroid/os/Handler;

    const/4 v1, 0x0

    invoke-virtual {v0, v1}, Landroid/os/Handler;->removeCallbacksAndMessages(Ljava/lang/Object;)V

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->worker:Landroid/os/Handler;

    if-eqz v0, :cond_0

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->worker:Landroid/os/Handler;

    invoke-virtual {v0, v1}, Landroid/os/Handler;->removeCallbacksAndMessages(Ljava/lang/Object;)V

    :cond_0
    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->thread:Landroid/os/HandlerThread;

    if-eqz v0, :cond_1

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->thread:Landroid/os/HandlerThread;

    invoke-virtual {v0}, Landroid/os/HandlerThread;->quitSafely()Z

    :cond_1
    iput-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->worker:Landroid/os/Handler;

    iput-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->thread:Landroid/os/HandlerThread;

    return-void
.end method
