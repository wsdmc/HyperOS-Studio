package com.android.internal.tristate;

/** Stable settings contract shared by the Settings page and system_server. */
public final class TristateConfig {
    private TristateConfig() {}
    public static final String PREFIX = "oplus_tristate_";
    public static final String[] KEYS = {PREFIX + "up", PREFIX + "middle", PREFIX + "down"};
    public static final String[] DEFAULTS = {"silent", "vibrate", "ring"};
    public static final String[] ACTIONS = {
        "ring", "vibrate", "silent", "launch_ai_memory", "mute", "zen_mode",
        "launch_peep_protection", "launch_voice_note", "launch_voice_assistant",
        "launch_camera", "turn_on_torch", "screen_shot", "launch_calculator",
        "launch_screen_recorder", "wechat_pay", "wechat_scan", "alipay_pay", "alipay_scan",
        "toast", "torch_on", "torch_off", "bluetooth_on", "bluetooth_off", "bluetooth_toggle",
        "record_start", "record_stop", "screen_record_start", "screen_record_stop", "screen_record_toggle",
        "coloros_screenshot", "breeno_screen", "breeno_memory", "camera_secure", "video_start", "video_stop",
        "charging_enable", "charging_disable", "clash_v3_start", "clash_v3_stop", "clash_v3_toggle",
        "clash_v2_start", "clash_v2_stop", "clash_v2_toggle", "clash_meta_start", "clash_meta_stop", "clash_meta_toggle",
        "custom_script", "none"
    };
    public static final String[] CHINESE = {
        "响铃", "震动", "静音", "超级小爱记忆", "静音模式（切换）", "勿扰模式（切换）",
        "全局防窥（切换）", "语音笔记", "超级小爱", "相机", "手电筒（切换）", "截屏",
        "计算器", "录屏", "微信付款码", "微信扫一扫", "支付宝付款码", "支付宝扫一扫",
        "显示提示", "打开手电筒", "关闭手电筒", "打开蓝牙", "关闭蓝牙", "切换蓝牙",
        "开始录音", "停止录音", "开始录屏", "停止录屏", "切换录屏",
        "ColorOS 截屏", "小布识屏", "小布记忆", "锁屏相机", "开始录像（音量键）", "停止录像（音量键）",
        "允许电池充电", "暂停电池充电", "Clash v3 开启", "Clash v3 关闭", "Clash v3 切换",
        "Clash v2 开启", "Clash v2 关闭", "Clash v2 切换", "Clash Meta 开启", "Clash Meta 关闭", "Clash Meta 切换",
        "自定义脚本", "无"
    };
    public static final String[] ENGLISH = {
        "Ring", "Vibrate", "Silent", "XiaoAI Memory", "Toggle silent mode", "Toggle Do Not Disturb",
        "Toggle privacy screen", "Voice note", "XiaoAI", "Camera", "Toggle flashlight", "Screenshot",
        "Calculator", "Screen recorder", "WeChat payment code", "WeChat scanner", "Alipay payment code", "Alipay scanner",
        "Show message", "Flashlight on", "Flashlight off", "Bluetooth on", "Bluetooth off", "Toggle Bluetooth",
        "Start audio recording", "Stop audio recording", "Start screen recording", "Stop screen recording", "Toggle screen recording",
        "ColorOS screenshot", "Breeno screen recognition", "Breeno memory", "Secure camera", "Start video (volume key)", "Stop video (volume key)",
        "Allow battery charging", "Pause battery charging", "Clash v3 on", "Clash v3 off", "Toggle Clash v3",
        "Clash v2 on", "Clash v2 off", "Toggle Clash v2", "Clash Meta on", "Clash Meta off", "Toggle Clash Meta",
        "Custom script", "None"
    };
    public static String value(String raw, int position) {
        if (raw == null) return DEFAULTS[position - 1];
        for (String action : ACTIONS) if (action.equals(raw)) return raw;
        return "none"; // Corrupt or removed actions never launch another action.
    }
    public static int index(String action) {
        for (int i = 0; i < ACTIONS.length; i++) if (ACTIONS[i].equals(action)) return i;
        return ACTIONS.length - 1;
    }
    public static int ringer(String action) {
        return "ring".equals(action) ? 2 : "vibrate".equals(action) ? 1 : "silent".equals(action) ? 0 : -1;
    }
    public static boolean requiresUnlock(String action) {
        return ringer(action) < 0 && !"none".equals(action) && !"mute".equals(action)
            && !"zen_mode".equals(action) && !"turn_on_torch".equals(action)
            && !"launch_peep_protection".equals(action) && !"torch_on".equals(action)
            && !"torch_off".equals(action) && !action.startsWith("bluetooth_")
            && !"record_stop".equals(action) && !"screen_record_stop".equals(action)
            && !"camera_secure".equals(action) && !action.startsWith("charging_")
            && !"toast".equals(action);
    }
}
