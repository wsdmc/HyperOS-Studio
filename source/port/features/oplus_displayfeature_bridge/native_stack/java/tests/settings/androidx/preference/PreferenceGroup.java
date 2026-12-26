package androidx.preference;
import android.content.Context;import java.util.ArrayList;
public class PreferenceGroup extends Preference {public final ArrayList<Preference> children=new ArrayList<>();public PreferenceGroup(Context c){super(c);}public boolean addPreference(Preference p){children.add(p);p.parent=this;return true;}public Preference findPreference(CharSequence k){for(Preference p:children){if(k.equals(p.key))return p;if(p instanceof PreferenceGroup){Preference q=((PreferenceGroup)p).findPreference(k);if(q!=null)return q;}}return null;}}
