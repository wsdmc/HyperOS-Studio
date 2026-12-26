#pragma once
#include <stdint.h>
constexpr int MI_VERSION = 2;
constexpr char MI_HASH[] = "f8886a701012d522ea9977256f52b3c47596963d";
constexpr uint32_t MI_getBatteryAuthentic = 1;
constexpr uint32_t MI_getBatteryCapacity = 2;
constexpr uint32_t MI_getBatteryChargeFull = 3;
constexpr uint32_t MI_getBatteryChargeType = 4;
constexpr uint32_t MI_getBatteryCommonInfo = 55;
constexpr uint32_t MI_getBatteryCycleCount = 5;
constexpr uint32_t MI_getBatteryIbat = 6;
constexpr uint32_t MI_getBatteryResistance = 7;
constexpr uint32_t MI_getBatterySoh = 8;
constexpr uint32_t MI_getBatteryTbat = 9;
constexpr uint32_t MI_getBatteryThermaLevel = 10;
constexpr uint32_t MI_getBatteryVbat = 11;
constexpr uint32_t MI_getBtTransferStartState = 12;
constexpr uint32_t MI_getCarChargingType = 13;
constexpr uint32_t MI_getChargeCommonInfo = 53;
constexpr uint32_t MI_getChargingPowerMax = 14;
constexpr uint32_t MI_getCoolModeState = 15;
constexpr uint32_t MI_getFastChargeModeStatus = 16;
constexpr uint32_t MI_getInputSuspendState = 17;
constexpr uint32_t MI_getInterfaceHash = 16777214;
constexpr uint32_t MI_getInterfaceVersion = 16777215;
constexpr uint32_t MI_getMiChargePath = 18;
constexpr uint32_t MI_getNightChargingState = 19;
constexpr uint32_t MI_getPSValue = 20;
constexpr uint32_t MI_getPdApdoMax = 21;
constexpr uint32_t MI_getPdAuthentication = 22;
constexpr uint32_t MI_getQuickChargeType = 23;
constexpr uint32_t MI_getSBState = 24;
constexpr uint32_t MI_getSocDecimal = 25;
constexpr uint32_t MI_getSocDecimalRate = 26;
constexpr uint32_t MI_getTxAdapt = 27;
constexpr uint32_t MI_getTypeCCommonInfo = 51;
constexpr uint32_t MI_getUsbCurrent = 28;
constexpr uint32_t MI_getUsbVoltage = 29;
constexpr uint32_t MI_getWirelessChargingStatus = 30;
constexpr uint32_t MI_getWirelessFwStatus = 31;
constexpr uint32_t MI_getWirelessReverseStatus = 32;
constexpr uint32_t MI_isBatteryLifeFunctionSupported = 33;
constexpr uint32_t MI_isDPConnected = 34;
constexpr uint32_t MI_isFunctionSupported = 35;
constexpr uint32_t MI_isUSB32 = 36;
constexpr uint32_t MI_isWirelessChargingSupported = 37;
constexpr uint32_t MI_isWiressFwUpdateSupported = 38;
constexpr uint32_t MI_setBatteryCommonInfo = 56;
constexpr uint32_t MI_setBtState = 39;
constexpr uint32_t MI_setBtTransferStartState = 40;
constexpr uint32_t MI_setChargeCommonInfo = 54;
constexpr uint32_t MI_setCoolModeState = 41;
constexpr uint32_t MI_setInputSuspendState = 42;
constexpr uint32_t MI_setMiChargePath = 43;
constexpr uint32_t MI_setNightChargingState = 44;
constexpr uint32_t MI_setRxCr = 45;
constexpr uint32_t MI_setSBState = 46;
constexpr uint32_t MI_setSmCountReset = 47;
constexpr uint32_t MI_setTypeCCommonInfo = 52;
constexpr uint32_t MI_setUpdateWirelessFw = 48;
constexpr uint32_t MI_setWirelessChargingEnabled = 49;
constexpr uint32_t MI_setWlsTxSpeed = 50;
constexpr uint32_t OP_getAcType = 4;
constexpr uint32_t OP_getBattAuthenticate = 5;
constexpr uint32_t OP_getBattGaugeInfo = 126;
constexpr uint32_t OP_getBattPPSChgIng = 6;
constexpr uint32_t OP_getBattPPSChgPower = 7;
constexpr uint32_t OP_getBattParamNoplug = 8;
constexpr uint32_t OP_getBattShortIcOtpStatus = 9;
constexpr uint32_t OP_getBattSubCurrent = 10;
constexpr uint32_t OP_getBattVoocChgIng = 11;
constexpr uint32_t OP_getBatteryVoltageNow = 12;
constexpr uint32_t OP_getBccCsvData = 13;
constexpr uint32_t OP_getBccExpStatus = 14;
constexpr uint32_t OP_getBmsHeatingRunningStatus = 15;
constexpr uint32_t OP_getBmsHeatingStatus = 16;
constexpr uint32_t OP_getChargerControl = 17;
constexpr uint32_t OP_getChargerCoolDown = 18;
constexpr uint32_t OP_getChargerCriticalLog = 19;
constexpr uint32_t OP_getChargerIdVolt = 20;
constexpr uint32_t OP_getChargerLog = 21;
constexpr uint32_t OP_getChargingModeInGsmCall = 122;
constexpr uint32_t OP_getChgConfig = 128;
constexpr uint32_t OP_getChgOlcConfig = 114;
constexpr uint32_t OP_getCpVbatDeviation = 120;
constexpr uint32_t OP_getCustomSelectChgMode = 22;
constexpr uint32_t OP_getDeepSleepClustersSleepWake = 133;
constexpr uint32_t OP_getDevinfoFastchg = 23;
constexpr uint32_t OP_getFastCharge = 24;
constexpr uint32_t OP_getInterfaceHash = 16777214;
constexpr uint32_t OP_getInterfaceVersion = 16777215;
constexpr uint32_t OP_getParallelChgMosTestResult = 25;
constexpr uint32_t OP_getPowerbankInfo = 134;
constexpr uint32_t OP_getPsyAcOnline = 26;
constexpr uint32_t OP_getPsyBatteryCC = 27;
constexpr uint32_t OP_getPsyBatteryCurrentNow = 28;
constexpr uint32_t OP_getPsyBatteryFcc = 29;
constexpr uint32_t OP_getPsyBatteryHmac = 30;
constexpr uint32_t OP_getPsyBatteryLevel = 31;
constexpr uint32_t OP_getPsyBatteryNotify = 32;
constexpr uint32_t OP_getPsyBatteryPchg = 33;
constexpr uint32_t OP_getPsyBatteryPchgResetCount = 34;
constexpr uint32_t OP_getPsyBatteryRm = 35;
constexpr uint32_t OP_getPsyBatterySN = 125;
constexpr uint32_t OP_getPsyBatteryShortFeature = 36;
constexpr uint32_t OP_getPsyBatteryShortStatus = 37;
constexpr uint32_t OP_getPsyBatteryStatus = 38;
constexpr uint32_t OP_getPsyBatteryTemp = 39;
constexpr uint32_t OP_getPsyChargeTech = 40;
constexpr uint32_t OP_getPsyFastChgType = 41;
constexpr uint32_t OP_getPsyInputCurrent = 42;
constexpr uint32_t OP_getPsyOtgOnline = 43;
constexpr uint32_t OP_getPsyOtgSwitch = 44;
constexpr uint32_t OP_getPsyPcPortOnline = 45;
constexpr uint32_t OP_getPsyQGVbatDeviation = 46;
constexpr uint32_t OP_getPsyTypeOrientation = 47;
constexpr uint32_t OP_getPsyUsbOnline = 48;
constexpr uint32_t OP_getPsyUsbStatus = 49;
constexpr uint32_t OP_getPsyWirelessRX = 50;
constexpr uint32_t OP_getPsyWirelessRxVersion = 51;
constexpr uint32_t OP_getPsyWirelessTX = 52;
constexpr uint32_t OP_getPsyWirelessTxVersion = 53;
constexpr uint32_t OP_getQgVbatDeviation = 54;
constexpr uint32_t OP_getQuickModeGain = 55;
constexpr uint32_t OP_getReserveSocDebug = 56;
constexpr uint32_t OP_getSmartChgMode = 57;
constexpr uint32_t OP_getUIsohValue = 58;
constexpr uint32_t OP_getUisohDebugParameterInfo = 59;
constexpr uint32_t OP_getUsbCurrentEyeDiagram = 130;
constexpr uint32_t OP_getUsbInputCurrentNow = 60;
constexpr uint32_t OP_getUsbPrimalType = 61;
constexpr uint32_t OP_getWiredOtgOnline = 62;
constexpr uint32_t OP_getWirelessAdapterPower = 63;
constexpr uint32_t OP_getWirelessCapacity = 64;
constexpr uint32_t OP_getWirelessChargePumpEn = 65;
constexpr uint32_t OP_getWirelessCurrentNow = 66;
constexpr uint32_t OP_getWirelessDeviated = 67;
constexpr uint32_t OP_getWirelessOnline = 68;
constexpr uint32_t OP_getWirelessPenPresent = 69;
constexpr uint32_t OP_getWirelessPtmcId = 70;
constexpr uint32_t OP_getWirelessRXEnable = 71;
constexpr uint32_t OP_getWirelessRealType = 72;
constexpr uint32_t OP_getWirelessTXEnable = 73;
constexpr uint32_t OP_getWirelessUserSleepMode = 74;
constexpr uint32_t OP_getWirelessVoltageNow = 75;
constexpr uint32_t OP_healthd_update_ui_soc_decimal = 76;
constexpr uint32_t OP_setBatteryLogPush = 121;
constexpr uint32_t OP_setBobStatus = 118;
constexpr uint32_t OP_setCV = 132;
constexpr uint32_t OP_setChargeEMMode = 80;
constexpr uint32_t OP_setChargerControl = 81;
constexpr uint32_t OP_setChargerCoolDown = 82;
constexpr uint32_t OP_setChargerCriticalLog = 83;
constexpr uint32_t OP_setChargerCycle = 84;
constexpr uint32_t OP_setChargerFactoryModeTest = 85;
constexpr uint32_t OP_setChargerLog = 86;
constexpr uint32_t OP_setChargingModeInGsmCall = 123;
constexpr uint32_t OP_setChgConfig = 127;
constexpr uint32_t OP_setChgOlcConfig = 115;
constexpr uint32_t OP_setChgRusConfig = 124;
constexpr uint32_t OP_setChgStatusToBcc = 87;
constexpr uint32_t OP_setCustomSelectChgMode = 88;
constexpr uint32_t OP_setFastchgFwUpdate = 89;
constexpr uint32_t OP_setPsyMmiChgEn = 90;
constexpr uint32_t OP_setPsyOtgSwitch = 91;
constexpr uint32_t OP_setPsySlowChgEn = 119;
constexpr uint32_t OP_setReserveSocDebug = 92;
constexpr uint32_t OP_setShipMode = 93;
constexpr uint32_t OP_setSmartChgMode = 94;
constexpr uint32_t OP_setSmartCoolDown = 95;
constexpr uint32_t OP_setSuperEnduranceCount = 117;
constexpr uint32_t OP_setSuperEnduranceStatus = 116;
constexpr uint32_t OP_setTbattPwrOff = 96;
constexpr uint32_t OP_setUisohDebugInfo = 97;
constexpr uint32_t OP_setUsbEyeDiagram = 129;
constexpr uint32_t OP_setUsbPrimalType = 98;
constexpr uint32_t OP_setWirelessChargePumpEn = 99;
constexpr uint32_t OP_setWirelessFtmMode = 100;
constexpr uint32_t OP_setWirelessIconDelay = 101;
constexpr uint32_t OP_setWirelessIdtAdcTest = 102;
constexpr uint32_t OP_setWirelessPenSoc = 103;
constexpr uint32_t OP_setWirelessRXEnable = 104;
constexpr uint32_t OP_setWirelessTXEnable = 105;
constexpr uint32_t OP_setWirelessUserSleepMode = 106;
constexpr uint32_t OP_setWlsThirdPartitionInfo = 107;
inline bool miIsStringGetter(uint32_t code) { switch(code) {
case 1:
case 2:
case 3:
case 4:
case 5:
case 6:
case 7:
case 8:
case 9:
case 10:
case 11:
case 12:
case 13:
case 14:
case 15:
case 16:
case 17:
case 18:
case 19:
case 20:
case 21:
case 22:
case 23:
case 24:
case 25:
case 26:
case 27:
case 28:
case 29:
case 30:
case 31:
case 32:
case 51:
case 53:
case 55:
return true; default:return false; } }
inline bool miIsSetter(uint32_t code) { switch(code) {
case 39:
case 40:
case 41:
case 42:
case 43:
case 44:
case 45:
case 46:
case 47:
case 48:
case 49:
case 50:
case 52:
case 54:
case 56:
return true; default:return false; } }
