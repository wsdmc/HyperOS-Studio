.class public Lcom/android/server/display/DisplayPowerControllerImpl;
.super Ljava/lang/Object;
.method private adjustBrightnessByBattery(FLcom/android/server/display/brightness/BrightnessReason;)F
    .locals 3
    .param p1, "brightness"    # F
    .param p2, "reason"    # Lcom/android/server/display/brightness/BrightnessReason;

    .line 4410
    move v0, p1

    .line 4411
    .local v0, "newBrightness":F
    iget v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mLowBatteryLimitBrightness:F

    iget v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mBatteryThermalLimitBrightness:F

    invoke-static {v0, v1, v2}, Landroid/util/MathUtils;->min(FFF)F

    move-result v0

    .line 4413
    cmpl-float v1, v0, p1

    if-eqz v1, :cond_0

    .line 4414
    const/16 v1, 0x800

    invoke-virtual {p2, v1}, Lcom/android/server/display/brightness/BrightnessReason;->addModifier(I)V

    .line 4416
    :cond_0
    return v0
.end method

.method private adjustBrightnessByOpr(FLcom/android/server/display/brightness/BrightnessReason;)F
    .locals 10
    .param p1, "brightness"    # F
    .param p2, "reason"    # Lcom/android/server/display/brightness/BrightnessReason;

    .line 3933
    iget-object v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDisplayDeviceConfig:Lcom/android/server/display/DisplayDeviceConfig;

    const-string/jumbo v1, "DisplayPowerControllerImpl"

    if-nez v0, :cond_0

    .line 3934
    const-string/jumbo v0, "adjustBrightnessByOpr: no valid display device config!"

    invoke-static {v1, v0}, Landroid/util/Slog;->e(Ljava/lang/String;Ljava/lang/String;)I

    .line 3935
    return p1

    .line 3940
    :cond_0
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getOprAmbientLuxThresholdForCurrentState()I

    move-result v0

    .line 3942
    .local v0, "effectiveLuxThreshold":I
    iget-object v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutomaticBrightnessControllerImpl:Lcom/android/server/display/AutomaticBrightnessControllerImpl;

    if-eqz v2, :cond_1

    .line 3943
    invoke-virtual {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getCurrentAmbientLux()F

    move-result v2

    int-to-float v3, v0

    cmpl-float v2, v2, v3

    if-lez v2, :cond_1

    const/4 v2, 0x1

    goto :goto_0

    :cond_1
    const/4 v2, 0x0

    .line 3944
    .local v2, "shouldResetScreenGrayscaleState":Z
    :goto_0
    iget-boolean v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mPendingResetGrayscaleStateForOpr:Z

    if-eq v3, v2, :cond_2

    .line 3945
    iput-boolean v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mPendingResetGrayscaleStateForOpr:Z

    .line 3946
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->resetScreenGrayscaleState()V

    .line 3951
    :cond_2
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->shouldUsePrivacyOprBrightness()Z

    move-result v3

    if-eqz v3, :cond_3

    .line 3952
    iget v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mPrivacyOprMaxNitThreshold:I

    goto :goto_1

    :cond_3
    iget v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mOprMaxNitThreshold:I

    .line 3953
    .local v3, "effectiveMaxNitThreshold":I
    :goto_1
    iget-object v4, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDisplayDeviceConfig:Lcom/android/server/display/DisplayDeviceConfig;

    int-to-float v5, v3

    invoke-virtual {v4, v5}, Lcom/android/server/display/DisplayDeviceConfig;->getBrightnessFromNit(F)F

    move-result v4

    .line 3956
    .local v4, "maxOprBrightness":F
    const/high16 v5, -0x40800000    # -1.0f

    cmpl-float v5, v4, v5

    if-nez v5, :cond_4

    .line 3957
    return p1

    .line 3959
    :cond_4
    iget-boolean v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mPendingResetGrayscaleStateForOpr:Z

    const/16 v6, 0x2000

    if-nez v5, :cond_6

    cmpl-float v5, p1, v4

    if-lez v5, :cond_6

    .line 3960
    iget-boolean v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDebug:Z

    if-eqz v5, :cond_5

    .line 3961
    const-string/jumbo v5, "adjustBrightnessByOpr: constrain brightnesswhen current lux is below opr ambient lux threshold."

    invoke-static {v1, v5}, Landroid/util/Slog;->d(Ljava/lang/String;Ljava/lang/String;)I

    .line 3964
    :cond_5
    invoke-virtual {p2, v6}, Lcom/android/server/display/brightness/BrightnessReason;->addModifier(I)V

    .line 3965
    return v4

    .line 3969
    :cond_6
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->shouldUsePrivacyOprBrightness()Z

    move-result v5

    if-eqz v5, :cond_7

    .line 3970
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getCurrentPrivacyGrayScaleForOpr()F

    move-result v5

    goto :goto_2

    .line 3971
    :cond_7
    iget v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScale:F

    :goto_2
    nop

    .line 3972
    .local v5, "grayScaleForOpr":F
    invoke-direct {p0, v5}, Lcom/android/server/display/DisplayPowerControllerImpl;->getRestrictedOprBrightnessForCurrentState(F)F

    move-result v7

    .line 3974
    .local v7, "restrictedOprBrightness":F
    invoke-static {v7}, Ljava/lang/Float;->isNaN(F)Z

    move-result v8

    if-eqz v8, :cond_8

    .line 3975
    return p1

    .line 3977
    :cond_8
    iget v8, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedMaxOprBrightness:F

    cmpl-float v8, v7, v8

    if-eqz v8, :cond_9

    .line 3978
    iput v7, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedMaxOprBrightness:F

    .line 3980
    :cond_9
    iget v8, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedMaxOprBrightness:F

    cmpl-float v8, p1, v8

    if-lez v8, :cond_c

    .line 3981
    iget-boolean v8, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDebug:Z

    if-eqz v8, :cond_a

    .line 3982
    new-instance v8, Ljava/lang/StringBuilder;

    invoke-direct {v8}, Ljava/lang/StringBuilder;-><init>()V

    const-string/jumbo v9, "adjustBrightnessByOpr: current brightness: "

    invoke-virtual {v8, v9}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v8

    invoke-virtual {v8, p1}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v8

    const-string/jumbo v9, " is constrained to target brightness: "

    invoke-virtual {v8, v9}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v8

    iget v9, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedMaxOprBrightness:F

    invoke-virtual {v8, v9}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v8

    invoke-virtual {v8}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v8

    invoke-static {v1, v8}, Landroid/util/Slog;->d(Ljava/lang/String;Ljava/lang/String;)I

    .line 3985
    :cond_a
    invoke-virtual {p2, v6}, Lcom/android/server/display/brightness/BrightnessReason;->addModifier(I)V

    .line 3986
    iget-boolean v6, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDebug:Z

    if-eqz v6, :cond_b

    iget-boolean v6, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mBoostMultiplierActive:Z

    if-eqz v6, :cond_b

    .line 3987
    new-instance v6, Ljava/lang/StringBuilder;

    invoke-direct {v6}, Ljava/lang/StringBuilder;-><init>()V

    const-string/jumbo v8, "adjustBrightnessByOpr: constrained by grayscale, grayScale="

    invoke-virtual {v6, v8}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6, v5}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v6

    const-string/jumbo v8, ", restrictedBrt="

    invoke-virtual {v6, v8}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6, v7}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v6

    invoke-virtual {v6}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v6

    invoke-static {v1, v6}, Landroid/util/Slog;->d(Ljava/lang/String;Ljava/lang/String;)I

    .line 3991
    :cond_b
    iget v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedMaxOprBrightness:F

    return v1

    .line 3993
    :cond_c
    return p1
.end method

.method private adjustBrightnessByPowerSaveMode(FLcom/android/server/display/brightness/BrightnessReason;)F
    .locals 2
    .param p1, "brightness"    # F
    .param p2, "reason"    # Lcom/android/server/display/brightness/BrightnessReason;

    .line 4045
    iget v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mMaxPowerSaveModeBrightness:F

    invoke-static {v0}, Ljava/lang/Float;->isNaN(F)Z

    move-result v0

    if-nez v0, :cond_0

    .line 4046
    iget v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mMaxPowerSaveModeBrightness:F

    invoke-static {v0, p1}, Landroid/util/MathUtils;->min(FF)F

    move-result v0

    .line 4047
    .local v0, "newBrightness":F
    cmpl-float v1, v0, p1

    if-eqz v1, :cond_0

    .line 4048
    const/16 v1, 0x4000

    invoke-virtual {p2, v1}, Lcom/android/server/display/brightness/BrightnessReason;->addModifier(I)V

    .line 4049
    return v0

    .line 4052
    .end local v0    # "newBrightness":F
    :cond_0
    return p1
.end method

.method private adjustBrightnessByThermal(FZLcom/android/server/display/brightness/BrightnessReason;)F
    .locals 9
    .param p1, "brightness"    # F
    .param p2, "isHdr"    # Z
    .param p3, "reason"    # Lcom/android/server/display/brightness/BrightnessReason;

    .line 2177
    move v0, p1

    .line 2179
    .local v0, "newBrightness":F
    iget-boolean v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalBrightnessControlAvailable:Z

    if-eqz v1, :cond_7

    .line 2180
    iget v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalMaxBrightness:F

    const/high16 v2, -0x40800000    # -1.0f

    cmpl-float v1, v1, v2

    if-eqz v1, :cond_4

    iget v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalMaxBrightness:F

    .line 2181
    invoke-static {v1}, Ljava/lang/Float;->isNaN(F)Z

    move-result v1

    if-nez v1, :cond_4

    .line 2182
    iget v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalMaxBrightness:F

    invoke-static {v1, p1}, Landroid/util/MathUtils;->min(FF)F

    move-result v0

    .line 2187
    invoke-virtual {p0, v0}, Lcom/android/server/display/DisplayPowerControllerImpl;->convertBrightnessToNit(F)F

    move-result v1

    .line 2188
    .local v1, "clampedNit":F
    iget v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalMaxBrightness:F

    cmpl-float v2, p1, v2

    const/4 v3, 0x1

    const/4 v4, 0x0

    if-lez v2, :cond_0

    move v2, v3

    goto :goto_0

    :cond_0
    move v2, v4

    .line 2189
    .local v2, "isThermalLimiting":Z
    :goto_0
    invoke-static {v1}, Ljava/lang/Float;->isNaN(F)Z

    move-result v5

    if-nez v5, :cond_1

    const/high16 v5, 0x43b40000    # 360.0f

    cmpg-float v5, v1, v5

    if-gtz v5, :cond_1

    move v5, v3

    goto :goto_1

    :cond_1
    move v5, v4

    .line 2192
    .local v5, "isLowBrightness":Z
    :goto_1
    if-eqz v2, :cond_3

    if-eqz v5, :cond_3

    .line 2193
    iget-boolean v4, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalLowBrightnessEventReported:Z

    if-nez v4, :cond_4

    .line 2194
    iget-boolean v4, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDebug:Z

    if-eqz v4, :cond_2

    .line 2195
    new-instance v4, Ljava/lang/StringBuilder;

    invoke-direct {v4}, Ljava/lang/StringBuilder;-><init>()V

    const-string/jumbo v6, "report dfx event: thermal low brightness detected, temp:"

    invoke-virtual {v4, v6}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    iget v6, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentTemperature:F

    invoke-virtual {v4, v6}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v4

    const-string/jumbo v6, ", brightness:"

    invoke-virtual {v4, v6}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    invoke-virtual {v4, p1}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v4

    const-string/jumbo v6, ", clampedNit:"

    invoke-virtual {v4, v6}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    invoke-virtual {v4, v1}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v4

    const-string/jumbo v6, ", displayId:"

    invoke-virtual {v4, v6}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    iget v6, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDisplayId:I

    invoke-virtual {v4, v6}, Ljava/lang/StringBuilder;->append(I)Ljava/lang/StringBuilder;

    move-result-object v4

    invoke-virtual {v4}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v4

    const-string/jumbo v6, "DisplayPowerControllerImpl"

    invoke-static {v6, v4}, Landroid/util/Slog;->d(Ljava/lang/String;Ljava/lang/String;)I

    .line 2199
    :cond_2
    new-instance v4, Lcom/miui/misight/MiEvent;

    const v6, 0x360fc8c6

    invoke-direct {v4, v6}, Lcom/miui/misight/MiEvent;-><init>(I)V

    .line 2200
    .local v4, "miEvent":Lcom/miui/misight/MiEvent;
    const-string/jumbo v6, "temp"

    iget v7, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentTemperature:F

    invoke-virtual {v4, v6, v7}, Lcom/miui/misight/MiEvent;->addFloat(Ljava/lang/String;F)Lcom/miui/misight/MiEvent;

    move-result-object v6

    .line 2201
    const-string/jumbo v7, "brightness"

    invoke-virtual {v6, v7, p1}, Lcom/miui/misight/MiEvent;->addFloat(Ljava/lang/String;F)Lcom/miui/misight/MiEvent;

    move-result-object v6

    iget v7, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDisplayId:I

    .line 2202
    const-string/jumbo v8, "displayId"

    invoke-virtual {v6, v8, v7}, Lcom/miui/misight/MiEvent;->addInt(Ljava/lang/String;I)Lcom/miui/misight/MiEvent;

    .line 2203
    invoke-static {v4}, Lcom/miui/misight/MiSight;->sendEvent(Lcom/miui/misight/MiEvent;)V

    .line 2204
    iput-boolean v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalLowBrightnessEventReported:Z

    .line 2205
    .end local v4    # "miEvent":Lcom/miui/misight/MiEvent;
    goto :goto_2

    .line 2207
    :cond_3
    iget-boolean v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalLowBrightnessEventReported:Z

    if-eqz v3, :cond_4

    .line 2208
    iput-boolean v4, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalLowBrightnessEventReported:Z

    .line 2214
    .end local v1    # "clampedNit":F
    .end local v2    # "isThermalLimiting":Z
    .end local v5    # "isLowBrightness":Z
    :cond_4
    :goto_2
    cmpl-float v1, v0, p1

    if-eqz v1, :cond_5

    .line 2215
    const/16 v1, 0x400

    invoke-virtual {p3, v1}, Lcom/android/server/display/brightness/BrightnessReason;->addModifier(I)V

    .line 2219
    :cond_5
    const/4 v1, 0x0

    cmpl-float v1, p1, v1

    if-lez v1, :cond_7

    if-nez p2, :cond_6

    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->isHdrScene()Z

    move-result v1

    if-nez v1, :cond_7

    .line 2220
    :cond_6
    iget v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mThermalMaxBrightness:F

    iget v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentConditionId:I

    iget v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentTemperature:F

    invoke-direct {p0, p1, v1, v2, v3}, Lcom/android/server/display/DisplayPowerControllerImpl;->startFullSceneThermalUsageStats(FFIF)V

    .line 2224
    :cond_7
    return v0
.end method

.method private adjustBrightnessToPeak(FZLcom/android/server/display/brightness/BrightnessReason;)F
    .locals 7
    .param p1, "brightness"    # F
    .param p2, "isHdrBrightness"    # Z
    .param p3, "reason"    # Lcom/android/server/display/brightness/BrightnessReason;

    .line 2252
    const/high16 v0, 0x3f800000    # 1.0f

    .line 2257
    .local v0, "currentMaxBrightness":F
    iget-boolean v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mOprHdrBrightnessControlAvailable:Z

    if-eqz v1, :cond_0

    if-eqz p2, :cond_0

    .line 2259
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->isHdrVideo()Z

    move-result v1

    if-eqz v1, :cond_0

    iget-object v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutomaticBrightnessControllerImpl:Lcom/android/server/display/AutomaticBrightnessControllerImpl;

    if-eqz v1, :cond_0

    .line 2261
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getCurrentHdrMaxBrightness()F

    move-result v0

    .line 2262
    iput v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mLastMaxBrightness:F

    .line 2263
    invoke-static {p1, v0}, Landroid/util/MathUtils;->min(FF)F

    move-result v1

    return v1

    .line 2266
    :cond_0
    invoke-virtual {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->isSupportPeakBrightness()Z

    move-result v1

    if-nez v1, :cond_1

    invoke-virtual {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->clampHdrBrightnessIfNeeded()Z

    move-result v1

    if-eqz v1, :cond_c

    :cond_1
    iget-object v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutomaticBrightnessControllerImpl:Lcom/android/server/display/AutomaticBrightnessControllerImpl;

    if-eqz v1, :cond_c

    .line 2268
    iget-object v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutomaticBrightnessControllerImpl:Lcom/android/server/display/AutomaticBrightnessControllerImpl;

    invoke-virtual {v1}, Lcom/android/server/display/AutomaticBrightnessControllerImpl;->getCurrentAmbientLux()F

    move-result v1

    .line 2269
    .local v1, "currentLux":F
    invoke-virtual {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->clampHdrBrightnessIfNeeded()Z

    move-result v2

    if-nez v2, :cond_2

    .line 2270
    invoke-virtual {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getMaxHbmBrightnessForPeak()F

    move-result v0

    goto :goto_0

    .line 2271
    :cond_2
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->isHdrVideo()Z

    move-result v2

    if-eqz v2, :cond_3

    .line 2272
    invoke-virtual {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getClampedHdrBrightnessForOprOptimize()F

    move-result v0

    .line 2275
    :cond_3
    :goto_0
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->isHdrVideo()Z

    move-result v2

    if-eqz v2, :cond_6

    iget-boolean v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutoBrightnessEnable:Z

    if-eqz v2, :cond_6

    sget v2, Lcom/android/server/display/DisplayPowerControllerImpl;->PEAK_BRIGHTNESS_AMBIENT_LUX_THRESHOLD:I

    int-to-float v2, v2

    cmpl-float v2, v1, v2

    if-lez v2, :cond_6

    iget v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScale:F

    .line 2278
    invoke-direct {p0, v2}, Lcom/android/server/display/DisplayPowerControllerImpl;->isGrayScaleLegal(F)Z

    move-result v2

    if-eqz v2, :cond_4

    iget v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScale:F

    sget v3, Lcom/android/server/display/DisplayPowerControllerImpl;->PEAK_BRIGHTNESS_GRAY_SCALE_THRESHOLD:I

    int-to-float v3, v3

    cmpg-float v2, v2, v3

    if-lez v2, :cond_5

    :cond_4
    iget-boolean v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mEnablePeakForIllegalGrayscale:Z

    if-eqz v2, :cond_6

    :cond_5
    const/4 v2, 0x1

    goto :goto_1

    :cond_6
    const/4 v2, 0x0

    .line 2281
    .local v2, "shouldApplyPeakBrightness":Z
    :goto_1
    const-string/jumbo v3, ", current gray scale: "

    const-string/jumbo v4, "DisplayPowerControllerImpl"

    if-eqz v2, :cond_9

    .line 2283
    if-eqz p2, :cond_b

    .line 2285
    iget-boolean v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mUltraPeakBrightnessAvailable:Z

    if-eqz v5, :cond_7

    iget v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScale:F

    sget v6, Lcom/android/server/display/DisplayPowerControllerImpl;->ULTRA_PEAK_BRIGHTNESS_GRAY_SCALE_THRESHOLD:I

    int-to-float v6, v6

    cmpl-float v5, v5, v6

    if-lez v5, :cond_7

    .line 2286
    sget v5, Lcom/android/server/display/DisplayPowerControllerImpl;->MAX_HBM_BRIGHTNESS_FOR_PEAK:F

    goto :goto_2

    :cond_7
    const/high16 v5, 0x3f800000    # 1.0f

    .line 2287
    .end local v0    # "currentMaxBrightness":F
    .local v5, "currentMaxBrightness":F
    :goto_2
    const/16 v0, 0x1000

    invoke-virtual {p3, v0}, Lcom/android/server/display/brightness/BrightnessReason;->addModifier(I)V

    .line 2288
    iget-boolean v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDebug:Z

    if-eqz v0, :cond_8

    .line 2289
    new-instance v0, Ljava/lang/StringBuilder;

    invoke-direct {v0}, Ljava/lang/StringBuilder;-><init>()V

    const-string/jumbo v6, "Apply peak brightness, currentLux: "

    invoke-virtual {v0, v6}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v0

    invoke-virtual {v0, v1}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v0

    invoke-virtual {v0, v3}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v0

    iget v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScale:F

    invoke-virtual {v0, v3}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v0

    const-string/jumbo v3, ", currentMaxBrightness: "

    invoke-virtual {v0, v3}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v0

    invoke-virtual {v0, v5}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v0

    invoke-virtual {v0}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v0

    invoke-static {v4, v0}, Landroid/util/Slog;->d(Ljava/lang/String;Ljava/lang/String;)I

    .line 2304
    :cond_8
    move v0, v5

    goto :goto_3

    .line 2296
    .end local v5    # "currentMaxBrightness":F
    .restart local v0    # "currentMaxBrightness":F
    :cond_9
    iget v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mLastMaxBrightness:F

    cmpl-float v5, v5, v0

    if-lez v5, :cond_b

    .line 2297
    iget-boolean v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDebug:Z

    if-eqz v5, :cond_a

    .line 2298
    new-instance v5, Ljava/lang/StringBuilder;

    invoke-direct {v5}, Ljava/lang/StringBuilder;-><init>()V

    const-string/jumbo v6, "Exit peak brightness, currentLux: "

    invoke-virtual {v5, v6}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v5

    invoke-virtual {v5, v1}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v5

    invoke-virtual {v5, v3}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v3

    iget v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScale:F

    invoke-virtual {v3, v5}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v3

    invoke-virtual {v3}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v3

    invoke-static {v4, v3}, Landroid/util/Slog;->d(Ljava/lang/String;Ljava/lang/String;)I

    .line 2301
    :cond_a
    const/high16 v3, 0x7fc00000    # Float.NaN

    iput v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScale:F

    .line 2304
    :cond_b
    :goto_3
    iput v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mLastMaxBrightness:F

    .line 2306
    .end local v1    # "currentLux":F
    .end local v2    # "shouldApplyPeakBrightness":Z
    :cond_c
    invoke-static {p1, v0}, Landroid/util/MathUtils;->min(FF)F

    move-result p1

    .line 2307
    return p1
.end method

.method private applyWhitelistBrightnessCapForManual(F)F
    .locals 2
    .param p1, "currentBrightness"    # F

    .line 1253
    iget-boolean v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mSupportWhitelistBrightnessCap:Z

    if-eqz v0, :cond_3

    iget-boolean v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutoBrightnessEnable:Z

    if-nez v0, :cond_3

    iget-boolean v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedSunlightMode:Z

    if-eqz v0, :cond_0

    goto :goto_0

    .line 1256
    :cond_0
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getWhitelistBrightnessCapForAllVisible()F

    move-result v0

    .line 1257
    .local v0, "whitelistCap":F
    invoke-static {v0}, Ljava/lang/Float;->isNaN(F)Z

    move-result v1

    if-nez v1, :cond_1

    cmpl-float v1, p1, v0

    if-lez v1, :cond_1

    .line 1258
    const/4 v1, 0x1

    iput-boolean v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedWhitelistCap:Z

    .line 1259
    return v0

    .line 1261
    :cond_1
    iget-boolean v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedWhitelistCap:Z

    if-eqz v1, :cond_2

    invoke-static {v0}, Ljava/lang/Float;->isNaN(F)Z

    move-result v1

    if-eqz v1, :cond_2

    .line 1262
    const/4 v1, 0x0

    iput-boolean v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAppliedWhitelistCap:Z

    .line 1264
    :cond_2
    return p1

    .line 1254
    .end local v0    # "whitelistCap":F
    :cond_3
    :goto_0
    return p1
.end method

.method private getCurrentHdrMaxBrightness()F
    .locals 6

    .line 2312
    iget-boolean v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutoBrightnessEnable:Z

    const/4 v1, 0x0

    if-nez v0, :cond_0

    .line 2313
    iget-object v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mDisplayDeviceConfig:Lcom/android/server/display/DisplayDeviceConfig;

    iget-object v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mNitThresholdForHdr:[F

    aget v1, v2, v1

    invoke-virtual {v0, v1}, Lcom/android/server/display/DisplayDeviceConfig;->getBrightnessFromNit(F)F

    move-result v0

    .local v0, "hdrMaxBrightness":F
    goto :goto_1

    .line 2315
    .end local v0    # "hdrMaxBrightness":F
    :cond_0
    iget-object v0, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutomaticBrightnessControllerImpl:Lcom/android/server/display/AutomaticBrightnessControllerImpl;

    .line 2316
    invoke-virtual {v0}, Lcom/android/server/display/AutomaticBrightnessControllerImpl;->getCurrentAmbientLux()F

    move-result v0

    .line 2315
    invoke-direct {p0, v0}, Lcom/android/server/display/DisplayPowerControllerImpl;->getRestrictedLuxHdrBrightness(F)F

    move-result v0

    .line 2318
    .local v0, "luxLimitBrightness":F
    iget-object v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutomaticBrightnessControllerImpl:Lcom/android/server/display/AutomaticBrightnessControllerImpl;

    if-eqz v2, :cond_1

    iget-object v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mAutomaticBrightnessControllerImpl:Lcom/android/server/display/AutomaticBrightnessControllerImpl;

    .line 2319
    invoke-virtual {v2}, Lcom/android/server/display/AutomaticBrightnessControllerImpl;->getCurrentAmbientLux()F

    move-result v2

    iget v3, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mOprAmbientLuxThreshold:I

    int-to-float v3, v3

    iget-object v4, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mLuxThresholdForHdr:[F

    aget v4, v4, v1

    .line 2320
    invoke-static {v3, v4}, Landroid/util/MathUtils;->min(FF)F

    move-result v3

    cmpl-float v2, v2, v3

    if-lez v2, :cond_1

    const/4 v1, 0x1

    goto :goto_0

    :cond_1
    nop

    .line 2321
    .local v1, "shouldResetScreenGrayscaleState":Z
    :goto_0
    iget-boolean v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mPendingResetGrayscaleStateForOpr:Z

    if-eq v2, v1, :cond_2

    .line 2322
    iput-boolean v1, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mPendingResetGrayscaleStateForOpr:Z

    .line 2323
    invoke-direct {p0}, Lcom/android/server/display/DisplayPowerControllerImpl;->resetScreenGrayscaleState()V

    .line 2325
    :cond_2
    iget v2, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScaleForHdr:F

    invoke-direct {p0, v2}, Lcom/android/server/display/DisplayPowerControllerImpl;->getRestrictedOprHdrBrightness(F)F

    move-result v2

    .line 2326
    .local v2, "oprLimitBrightness":F
    invoke-static {v2, v0}, Landroid/util/MathUtils;->min(FF)F

    move-result v3

    .line 2327
    .local v3, "hdrMaxBrightness":F
    new-instance v4, Ljava/lang/StringBuilder;

    invoke-direct {v4}, Ljava/lang/StringBuilder;-><init>()V

    const-string/jumbo v5, "luxLimitBrightness:"

    invoke-virtual {v4, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    invoke-virtual {v4, v0}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v4

    const-string/jumbo v5, ", oprLimitBrightness:"

    invoke-virtual {v4, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    invoke-virtual {v4, v2}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v4

    const-string/jumbo v5, ", mCurrentGrayScaleForHdr:"

    invoke-virtual {v4, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    iget v5, p0, Lcom/android/server/display/DisplayPowerControllerImpl;->mCurrentGrayScaleForHdr:F

    invoke-virtual {v4, v5}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v4

    const-string/jumbo v5, ", hdrMaxBrightness:"

    invoke-virtual {v4, v5}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;

    move-result-object v4

    invoke-virtual {v4, v3}, Ljava/lang/StringBuilder;->append(F)Ljava/lang/StringBuilder;

    move-result-object v4

    invoke-virtual {v4}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;

    move-result-object v4

    const-string/jumbo v5, "DisplayPowerControllerImpl"

    invoke-static {v5, v4}, Landroid/util/Slog;->i(Ljava/lang/String;Ljava/lang/String;)I

    move v0, v3

    .line 2332
    .end local v1    # "shouldResetScreenGrayscaleState":Z
    .end local v2    # "oprLimitBrightness":F
    .end local v3    # "hdrMaxBrightness":F
    .local v0, "hdrMaxBrightness":F
    :goto_1
    return v0
.end method
