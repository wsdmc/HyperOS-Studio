package androidx.preference;
import android.content.Context;
public final class ListPreference extends Preference {public CharSequence[] entries,values;public String value;public CharSequence dialogTitle;public ListPreference(Context c){super(c);}public void setDialogTitle(CharSequence v){dialogTitle=v;}public void setEntries(CharSequence[] v){entries=v;}public void setEntryValues(CharSequence[] v){values=v;}public void setValue(String v){value=v;}}
