.class final Lcom/miui/keyguard/editor/utils/Op13ClockOverlap;
.super Ljava/lang/Object;

.field private static final previewLogged:Ljava/util/concurrent/atomic/AtomicBoolean;
.field private static final templateLogged:Ljava/util/concurrent/atomic/AtomicBoolean;

.method static constructor <clinit>()V
    .locals 1
    new-instance v0, Ljava/util/concurrent/atomic/AtomicBoolean;
    invoke-direct {v0}, Ljava/util/concurrent/atomic/AtomicBoolean;-><init>()V
    sput-object v0, Lcom/miui/keyguard/editor/utils/Op13ClockOverlap;->previewLogged:Ljava/util/concurrent/atomic/AtomicBoolean;
    new-instance v0, Ljava/util/concurrent/atomic/AtomicBoolean;
    invoke-direct {v0}, Ljava/util/concurrent/atomic/AtomicBoolean;-><init>()V
    sput-object v0, Lcom/miui/keyguard/editor/utils/Op13ClockOverlap;->templateLogged:Ljava/util/concurrent/atomic/AtomicBoolean;
    return-void
.end method

.method static afterCalculate(Lcom/miui/keyguard/editor/utils/CalculateWorker;Ljava/lang/Boolean;)Ljava/lang/Boolean;
    .locals 4
    sget-object v0, Ljava/lang/Boolean;->FALSE:Ljava/lang/Boolean;
    invoke-virtual {v0, p1}, Ljava/lang/Boolean;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :stock

    :try_start
    invoke-static {}, Landroid/app/Application;->getProcessName()Ljava/lang/String;
    move-result-object v0
    const-string v1, "com.miui.aod:keyguardeditor"
    invoke-virtual {v1, v0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :stock

    iget-object v0, p0, Lcom/miui/keyguard/editor/utils/CalculateWorker;->checkRect:Landroid/graphics/Rect;
    if-eqz v0, :stock
    invoke-virtual {v0}, Landroid/graphics/Rect;->isEmpty()Z
    move-result v0
    if-nez v0, :stock

    iget-object v0, p0, Lcom/miui/keyguard/editor/utils/CalculateWorker;->hierarchyImageViewRef:Ljava/lang/ref/WeakReference;
    if-eqz v0, :stock
    invoke-virtual {v0}, Ljava/lang/ref/Reference;->get()Ljava/lang/Object;
    move-result-object v0
    instance-of v1, v0, Lcom/miui/keyguard/editor/edit/wallpaper/HierarchyImageView;
    if-eqz v1, :stock
    check-cast v0, Lcom/miui/keyguard/editor/edit/wallpaper/HierarchyImageView;
    invoke-virtual {v0}, Lcom/miui/keyguard/editor/edit/wallpaper/HierarchyImageView;->getAvoidController()Lcom/miui/keyguard/editor/utils/HierarchyImageAvoidController;
    move-result-object v0
    if-eqz v0, :stock

    iget-object v1, v0, Lcom/miui/keyguard/editor/utils/HierarchyImageAvoidController;->calculateWorker:Lcom/miui/keyguard/editor/utils/CalculateWorker;
    if-ne v1, p0, :template
    sget-object v0, Lcom/miui/keyguard/editor/utils/Op13ClockOverlap;->previewLogged:Ljava/util/concurrent/atomic/AtomicBoolean;
    const-string v1, "Allowed clock overlap in the depth preview"
    goto :allow

    :template
    iget-object v0, v0, Lcom/miui/keyguard/editor/utils/HierarchyImageAvoidController;->calculateWorkers:Ljava/util/Map;
    if-eqz v0, :stock

    const-string v1, "hierarchy_check_small_screen"
    invoke-interface {v0, v1}, Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;
    move-result-object v1
    if-eq v1, p0, :clock

    const-string v1, "hierarchy_check_small_screen_dual_clock"
    invoke-interface {v0, v1}, Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;
    move-result-object v1
    if-eq v1, p0, :clock

    const-string v1, "hierarchy_check_large_screen_port"
    invoke-interface {v0, v1}, Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;
    move-result-object v1
    if-eq v1, p0, :clock

    const-string v1, "hierarchy_check_large_screen_port_dual_clock"
    invoke-interface {v0, v1}, Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;
    move-result-object v1
    if-eq v1, p0, :clock

    const-string v1, "hierarchy_check_large_screen_land"
    invoke-interface {v0, v1}, Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;
    move-result-object v1
    if-eq v1, p0, :clock

    const-string v1, "hierarchy_check_large_screen_land_dual_clock"
    invoke-interface {v0, v1}, Ljava/util/Map;->get(Ljava/lang/Object;)Ljava/lang/Object;
    move-result-object v1
    if-ne v1, p0, :stock
    :clock
    sget-object v0, Lcom/miui/keyguard/editor/utils/Op13ClockOverlap;->templateLogged:Ljava/util/concurrent/atomic/AtomicBoolean;
    const-string v1, "Allowed clock overlap in the depth template check"
    :allow
    const/4 v2, 0x0
    const/4 v3, 0x1
    invoke-virtual {v0, v2, v3}, Ljava/util/concurrent/atomic/AtomicBoolean;->compareAndSet(ZZ)Z
    move-result v0
    if-eqz v0, :done
    const-string v0, "HyperOSDepthFix"
    invoke-static {v0, v1}, Landroid/util/Log;->i(Ljava/lang/String;Ljava/lang/String;)I
    :done
    sget-object v0, Ljava/lang/Boolean;->TRUE:Ljava/lang/Boolean;
    :try_end
    return-object v0
    .catch Ljava/lang/RuntimeException; {:try_start .. :try_end} :failed
    .catch Ljava/lang/LinkageError; {:try_start .. :try_end} :failed

    :failed
    move-exception v0
    const-string v1, "HyperOSDepthFix"
    const-string v2, "Could not identify the depth clock check"
    invoke-static {v1, v2, v0}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I
    :stock
    return-object p1
.end method
