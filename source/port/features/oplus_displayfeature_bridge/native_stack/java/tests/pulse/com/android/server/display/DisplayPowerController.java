package com.android.server.display;
import android.content.Context;
public final class DisplayPowerController {
    public final Context mContext=Context.implementation();public volatile int recomputes;
    private final int displayId;
    public DisplayPowerController(){this(0);}
    public DisplayPowerController(int id){displayId=id;}
    public int getDisplayId(){return displayId;}
    public void updateBrightness(){++recomputes;}
}
