.class final Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;
.super Ljava/lang/Object;
.source "BatteryPageDisplay.java"


# annotations
.annotation system Ldalvik/annotation/EnclosingClass;
    value = Lorg/oneplus13/port/securityui/BatteryPageDisplay;
.end annotation

.annotation system Ldalvik/annotation/InnerClass;
    accessFlags = 0x1a
    name = "Sample"
.end annotation


# instance fields
.field current:Ljava/lang/Long;

.field cycles:Ljava/lang/Long;

.field design:Ljava/lang/Long;

.field firstUse:Ljava/lang/String;

.field full:Ljava/lang/Long;

.field power:Ljava/lang/Double;

.field production:Ljava/lang/String;

.field remaining:Ljava/lang/Long;

.field shutdown:Ljava/lang/Long;

.field temperature:Ljava/lang/Long;

.field voltage:Ljava/lang/Long;


# direct methods
.method private constructor <init>()V
    .locals 0

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method

.method static read()Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;
    .locals 3

    const-string v0, "/sys/class/oplus_chg/battery"

    const-string v1, "/sys/class/oplus_chg/common/subsystem/battery"

    const-string v2, "/sys/class/power_supply/battery"

    invoke-static {v2, v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->read(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;

    move-result-object v0

    return-object v0
.end method

.method private static read(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;
    .locals 12

    new-instance v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;

    invoke-direct {v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;-><init>()V

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v2, "/temp"

    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    filled-new-array {v1}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->temperature:Ljava/lang/Long;

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v2, "/device/battery/cycle_count"

    invoke-virtual {v1, v2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    new-instance v2, Ljava/lang/StringBuilder;

    invoke-direct {v2}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v2, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v2

    const-string v3, "/battery_cc"

    invoke-virtual {v2, v3}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v2

    invoke-virtual {v2}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v2

    filled-new-array {v1, v2}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->cycles:Ljava/lang/Long;

    iget-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->cycles:Ljava/lang/Long;

    const-wide/16 v2, 0x0

    const/4 v4, 0x0

    if-eqz v1, :cond_0

    iget-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->cycles:Ljava/lang/Long;

    invoke-virtual {v1}, Ljava/lang/Long;->longValue()J

    move-result-wide v5

    cmp-long v1, v5, v2

    if-gez v1, :cond_0

    iput-object v4, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->cycles:Ljava/lang/Long;

    :cond_0
    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v5, "/design_capacity"

    invoke-virtual {v1, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    new-instance v6, Ljava/lang/StringBuilder;

    invoke-direct {v6}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v6, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v5

    invoke-virtual {v5}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v5

    filled-new-array {v1, v5}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$800(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->design:Ljava/lang/Long;

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v5, "/battery_fcc"

    invoke-virtual {v1, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    new-instance v6, Ljava/lang/StringBuilder;

    invoke-direct {v6}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v6, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v5

    invoke-virtual {v5}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v5

    filled-new-array {v1, v5}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$800(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->full:Ljava/lang/Long;

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v5, "/vbat_uv"

    invoke-virtual {v1, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    new-instance v6, Ljava/lang/StringBuilder;

    invoke-direct {v6}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v6, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v5

    invoke-virtual {v5}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v5

    filled-new-array {v1, v5}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$800(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->shutdown:Ljava/lang/Long;

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v5, "/battery_manu_date"

    invoke-virtual {v1, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    new-instance v6, Ljava/lang/StringBuilder;

    invoke-direct {v6}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v6, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v5

    invoke-virtual {v5}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v5

    filled-new-array {v1, v5}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$900([Ljava/lang/String;)Ljava/lang/String;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->production:Ljava/lang/String;

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v5, "/battery_first_usage_date"

    invoke-virtual {v1, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    new-instance v6, Ljava/lang/StringBuilder;

    invoke-direct {v6}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v6, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v5

    invoke-virtual {v5}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v5

    filled-new-array {v1, v5}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$900([Ljava/lang/String;)Ljava/lang/String;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->firstUse:Ljava/lang/String;

    nop

    filled-new-array {p1, p2}, [Ljava/lang/String;

    move-result-object v1

    const/4 v5, 0x0

    move-object v6, v4

    move-object v7, v6

    :goto_0
    const/4 v8, 0x2

    if-ge v5, v8, :cond_7

    aget-object v8, v1, v5

    new-instance v9, Ljava/lang/StringBuilder;

    invoke-direct {v9}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v9, v8}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v8

    const-string v9, "/bcc_parms"

    invoke-virtual {v8, v9}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v8

    invoke-virtual {v8}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v8

    invoke-static {v8}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$1000(Ljava/lang/String;)Ljava/lang/String;

    move-result-object v8

    if-nez v8, :cond_1

    goto :goto_1

    :cond_1
    const-string v9, ","

    const/4 v10, -0x1

    invoke-virtual {v8, v9, v10}, Ljava/lang/String;->split(Ljava/lang/String;I)[Ljava/lang/String;

    move-result-object v8

    array-length v9, v8

    const/16 v10, 0xb

    if-gt v9, v10, :cond_2

    goto :goto_1

    :cond_2
    if-nez v6, :cond_3

    const/4 v6, 0x6

    aget-object v6, v8, v6

    invoke-static {v6}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$1100(Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v6

    invoke-static {v6}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$800(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object v6

    :cond_3
    if-nez v7, :cond_4

    aget-object v7, v8, v10

    invoke-static {v7}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$1100(Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v7

    invoke-static {v7}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$800(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object v7

    :cond_4
    iget-object v9, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    if-nez v9, :cond_5

    const/16 v9, 0x8

    aget-object v8, v8, v9

    invoke-static {v8}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$1100(Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v8

    if-eqz v8, :cond_5

    invoke-virtual {v8}, Ljava/lang/Long;->longValue()J

    move-result-wide v8

    neg-long v8, v8

    invoke-static {v8, v9}, Ljava/lang/Long;->valueOf(J)Ljava/lang/Long;

    move-result-object v8

    iput-object v8, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    :cond_5
    if-eqz v6, :cond_6

    if-eqz v7, :cond_6

    iget-object v8, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    if-eqz v8, :cond_6

    goto :goto_2

    :cond_6
    :goto_1
    add-int/lit8 v5, v5, 0x1

    goto :goto_0

    :cond_7
    :goto_2
    iget-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    if-nez v1, :cond_8

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v5, "/current_now"

    invoke-virtual {v1, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    filled-new-array {v1}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v1

    if-eqz v1, :cond_8

    invoke-virtual {v1}, Ljava/lang/Long;->longValue()J

    move-result-wide v8

    neg-long v8, v8

    invoke-static {v8, v9}, Ljava/lang/Long;->valueOf(J)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    :cond_8
    if-eqz v6, :cond_9

    if-eqz v7, :cond_9

    invoke-virtual {v6}, Ljava/lang/Long;->longValue()J

    move-result-wide v8

    invoke-virtual {v7}, Ljava/lang/Long;->longValue()J

    move-result-wide v10

    add-long/2addr v8, v10

    const-wide/16 v10, 0x2

    div-long/2addr v8, v10

    invoke-static {v8, v9}, Ljava/lang/Long;->valueOf(J)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->voltage:Ljava/lang/Long;

    iget-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    if-eqz v1, :cond_a

    invoke-virtual {v6}, Ljava/lang/Long;->longValue()J

    move-result-wide v5

    invoke-virtual {v7}, Ljava/lang/Long;->longValue()J

    move-result-wide v7

    add-long/2addr v5, v7

    long-to-double v5, v5

    iget-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->current:Ljava/lang/Long;

    invoke-virtual {v1}, Ljava/lang/Long;->longValue()J

    move-result-wide v7

    long-to-double v7, v7

    mul-double/2addr v5, v7

    const-wide v7, 0x412e848000000000L    # 1000000.0

    div-double/2addr v5, v7

    invoke-static {v5, v6}, Ljava/lang/Double;->valueOf(D)Ljava/lang/Double;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->power:Ljava/lang/Double;

    goto :goto_3

    :cond_9
    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    const-string v5, "/voltage_now"

    invoke-virtual {v1, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v1

    invoke-virtual {v1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v1

    filled-new-array {v1}, [Ljava/lang/String;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$1200(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object v1

    invoke-static {v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$800(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object v1

    iput-object v1, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->voltage:Ljava/lang/Long;

    :cond_a
    :goto_3
    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p0

    const-string v1, "/charge_now"

    invoke-virtual {p0, v1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p0

    invoke-virtual {p0}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object p0

    filled-new-array {p0}, [Ljava/lang/String;

    move-result-object p0

    invoke-static {p0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object p0

    invoke-static {p0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$1200(Ljava/lang/Long;)Ljava/lang/Long;

    move-result-object p0

    iput-object p0, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    iget-object p0, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    if-eqz p0, :cond_b

    iget-object p0, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    invoke-virtual {p0}, Ljava/lang/Long;->longValue()J

    move-result-wide v5

    cmp-long p0, v5, v2

    if-gez p0, :cond_b

    iput-object v4, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    :cond_b
    iget-object p0, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    if-nez p0, :cond_c

    new-instance p0, Ljava/lang/StringBuilder;

    invoke-direct {p0}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {p0, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p0

    const-string p2, "/battery_rm"

    invoke-virtual {p0, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p0

    invoke-virtual {p0}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object p0

    new-instance v1, Ljava/lang/StringBuilder;

    invoke-direct {v1}, Ljava/lang/StringBuilder;-><init>()V

    invoke-virtual {v1, p1}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p1

    invoke-virtual {p1, p2}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object p1

    invoke-virtual {p1}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object p1

    filled-new-array {p0, p1}, [Ljava/lang/String;

    move-result-object p0

    invoke-static {p0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay;->access$700([Ljava/lang/String;)Ljava/lang/Long;

    move-result-object p0

    iput-object p0, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    :cond_c
    iget-object p0, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    if-eqz p0, :cond_d

    iget-object p0, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    invoke-virtual {p0}, Ljava/lang/Long;->longValue()J

    move-result-wide p0

    cmp-long p0, p0, v2

    if-gez p0, :cond_d

    iput-object v4, v0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;->remaining:Ljava/lang/Long;

    :cond_d
    return-object v0
.end method
