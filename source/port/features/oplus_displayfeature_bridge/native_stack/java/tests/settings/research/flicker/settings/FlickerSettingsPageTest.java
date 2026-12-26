package research.flicker.settings;
import android.content.Context;import android.os.Handler;import android.provider.Settings;import androidx.preference.Preference;import androidx.preference.PreferenceGroup;import androidx.preference.ListPreference;import java.util.concurrent.TimeUnit;import java.util.concurrent.CountDownLatch;
public final class FlickerSettingsPageTest {
public static final class Page {final PreferenceGroup screen;Page(Context c){screen=new PreferenceGroup(c);}public PreferenceGroup getPreferenceScreen(){return screen;}}
static void render() throws Exception {Runnable r=Handler.work.poll(5,TimeUnit.SECONDS);assert r!=null;r.run();}
public static void main(String[] args) throws Exception {
Context context=new Context(10);Page page=new Page(context);PreferenceGroup category=new PreferenceGroup(context);page.screen.addPreference(category);Preference anchor=new Preference(context);anchor.setKey("dc_light");anchor.setOrder(7);category.addPreference(anchor);
Settings.Secure.values.put(10,"0");FlickerSettingsPage.prepare(page);ListPreference prepared=(ListPreference)page.screen.findPreference(FlickerSettingsPage.KEY);assert prepared!=null && !prepared.enabled && prepared.listener==null && Settings.Secure.writes==0;FlickerSettingsPage.resume(page);render();ListPreference p=(ListPreference)page.screen.findPreference(FlickerSettingsPage.KEY);
assert p!=null && p.parent==category && p.order==7 && !p.persistent && p.enabled;
assert p.entries.length==3 && p.values[0].equals("1") && p.values[1].equals("0") && p.values[2].equals("2") && p.value.equals("0") && Settings.Secure.writes==0;
assert !p.listener.onPreferenceChange(p,"invalid") && Settings.Secure.writes==0;
assert !p.listener.onPreferenceChange(p,"2");render();assert p.value.equals("2") && Settings.Secure.writeUser==10 && Settings.Secure.writes==1;
assert p.summary.toString().equals("\u5168\u4eae\u5ea6\u4f4e\u9891\u95ea") && !p.summary.toString().contains("\u672a\u786e\u8ba4");
Preference.OnPreferenceChangeListener old=p.listener;FlickerSettingsPage.pause(page);assert !p.enabled && p.listener==null;old.onPreferenceChange(p,"1");assert Settings.Secure.writes==1;
FlickerSettingsPage.resume(page);render();assert category.children.size()==2 && p.value.equals("2");
context.user=11;p.listener.onPreferenceChange(p,"1");render();assert Settings.Secure.writes==1 && !p.enabled && p.value==null;
FlickerSettingsPage.pause(page);FlickerSettingsPage.resume(page);render();assert Settings.Secure.readUser==11 && p.value==null && p.enabled;
Settings.Secure.failWrite=true;p.listener.onPreferenceChange(p,"1");render();assert !p.enabled && Settings.Secure.writes==1;Settings.Secure.failWrite=false;
FlickerSettingsPage.pause(page);FlickerSettingsPage.resume(page);render();Settings.Secure.failReadAfterWrite=true;p.listener.onPreferenceChange(p,"2");render();assert Settings.Secure.writes==2 && !p.enabled && p.value==null;Settings.Secure.failReadAfterWrite=false;
FlickerSettingsPage.pause(page);FlickerSettingsPage.resume(page);render();assert p.value.equals("2");Settings.Secure.mismatch=true;p.listener.onPreferenceChange(p,"2");render();assert !p.enabled && p.value==null;Settings.Secure.mismatch=false;
FlickerSettingsPage.pause(page);FlickerSettingsPage.resume(page);render();int priorWrites=Settings.Secure.writes;p.listener.onPreferenceChange(p,"0");render();assert p.value.equals("0") && Settings.Secure.values.get(11).equals("0") && Settings.Secure.writes==priorWrites+1;
FlickerSettingsPage.pause(page);Settings.Secure.values.put(11,"2");Settings.Secure.entered=new CountDownLatch(1);Settings.Secure.release=new CountDownLatch(1);
FlickerSettingsPage.resume(page);assert Settings.Secure.entered.await(5,TimeUnit.SECONDS);FlickerSettingsPage.pause(page);Settings.Secure.release.countDown();
assert !p.enabled && p.listener==null;Settings.Secure.entered=null;Settings.Secure.release=null;
FlickerSettingsPage.pause(page);System.out.println("actual-page binding: mask7, classic initial/save/reread, explicit-user Secure write/reread, pause/user/permission failure passed");
}}
