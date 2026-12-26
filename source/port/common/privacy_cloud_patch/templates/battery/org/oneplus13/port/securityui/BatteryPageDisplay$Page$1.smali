.class Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;
.super Ljava/lang/Object;
.source "BatteryPageDisplay.java"

# interfaces
.implements Ljava/lang/Runnable;


# annotations
.annotation system Ldalvik/annotation/EnclosingMethod;
    value = Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->run()V
.end annotation

.annotation system Ldalvik/annotation/InnerClass;
    accessFlags = 0x0
    name = null
.end annotation


# instance fields
.field final synthetic this$0:Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;

.field final synthetic val$sample:Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;


# direct methods
.method constructor <init>(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;)V
    .locals 0
    .annotation system Ldalvik/annotation/Signature;
        value = {
            "()V"
        }
    .end annotation

    iput-object p1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;->this$0:Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;

    iput-object p2, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;->val$sample:Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public run()V
    .locals 2

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;->this$0:Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;

    invoke-static {v0}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->access$400(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;)Z

    move-result v0

    if-eqz v0, :cond_0

    iget-object v0, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;->this$0:Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;

    iget-object v1, p0, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page$1;->val$sample:Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;

    invoke-static {v0, v1}, Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;->access$500(Lorg/oneplus13/port/securityui/BatteryPageDisplay$Page;Lorg/oneplus13/port/securityui/BatteryPageDisplay$Sample;)V

    :cond_0
    return-void
.end method
