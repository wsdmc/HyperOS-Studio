.method private static schedulerValidBrightnessCap(F)Z
    .locals 2
    const/4 v0, 0x0
    cmpg-float v1, p0, v0
    if-lez v1, :invalid
    const/high16 v1, 0x7f800000    # Float.POSITIVE_INFINITY
    cmpg-float v1, p0, v1
    if-gez v1, :invalid
    const/4 v0, 0x1
    :invalid
    return v0
.end method

.method private static schedulerCapBrightness(FF)F
    .locals 1
    invoke-static {p1}, Lcom/android/server/display/DisplayPowerControllerImpl;->schedulerValidBrightnessCap(F)Z
    move-result v0
    if-eqz v0, :unchanged
    invoke-static {p0, p1}, Ljava/lang/Math;->min(FF)F
    move-result p0
    :unchanged
    return p0
.end method

.method private static schedulerMergeBrightnessCaps(FF)F
    .locals 1
    invoke-static {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->schedulerValidBrightnessCap(F)Z
    move-result v0
    if-eqz v0, :second
    invoke-static {p0, p1}, Lcom/android/server/display/DisplayPowerControllerImpl;->schedulerCapBrightness(FF)F
    move-result p0
    return p0
    :second
    invoke-static {p1}, Lcom/android/server/display/DisplayPowerControllerImpl;->schedulerValidBrightnessCap(F)Z
    move-result v0
    if-eqz v0, :none
    return p1
    :none
    const/high16 v0, 0x7fc00000    # Float.NaN = no valid upper bound
    return v0
.end method
