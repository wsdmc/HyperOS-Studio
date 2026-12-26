package research.color;
import java.util.Arrays;
public final class UnifiedNativeRegression {
 static int checks;
 static void eq(int[] a,int[] b,String label){checks++;if(!Arrays.equals(a,b))throw new AssertionError(label+Arrays.toString(a));}
 public static void main(String[] args){
{
UnifiedColorEngine e=new UnifiedColorEngine();
UnifiedColorEngine.Session s=e.bind(10,new int[]{3,211,222,233,-12,15,16,-17,230},UnifiedColorEngineTest.DEFAULTS);
e.expert(s,10,0,false);
e.expert(s,8,260,true);
eq(e.saved(s),new int[]{3,211,222,233,-12,15,16,-17,260},"sequence0 step0 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,-12,15,16,-17,230},"sequence0 step0 actual output events");
e.expert(s,4,30,false);
eq(e.saved(s),new int[]{3,211,222,233,30,15,16,-17,260},"sequence0 step1 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,30,15,16,-17,230},"sequence0 step1 actual output events");
e.expert(s,10,0,false);
eq(e.saved(s),new int[]{3,211,222,233,30,15,16,-17,260},"sequence0 step2 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,30,15,16,-17,260},"sequence0 step2 actual output events");
}
{
UnifiedColorEngine e=new UnifiedColorEngine();
UnifiedColorEngine.Session s=e.bind(10,new int[]{3,211,222,233,-12,15,16,-17,230},UnifiedColorEngineTest.DEFAULTS);
e.expert(s,10,0,false);
e.expert(s,5,45,true);
eq(e.saved(s),new int[]{3,211,222,233,-12,45,16,-17,230},"sequence1 step0 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,-12,15,16,-17,230},"sequence1 step0 actual output events");
e.expert(s,8,240,false);
eq(e.saved(s),new int[]{3,211,222,233,-12,45,16,-17,240},"sequence1 step1 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,-12,15,16,-17,240},"sequence1 step1 actual output events");
e.expert(s,10,0,false);
eq(e.saved(s),new int[]{3,211,222,233,-12,45,16,-17,240},"sequence1 step2 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,-12,45,16,-17,240},"sequence1 step2 actual output events");
}
{
UnifiedColorEngine e=new UnifiedColorEngine();
UnifiedColorEngine.Session s=e.bind(10,new int[]{3,211,222,233,-12,15,16,-17,230},UnifiedColorEngineTest.DEFAULTS);
e.expert(s,10,0,false);
e.expert(s,1,155,true);
eq(e.saved(s),new int[]{3,155,222,233,-12,15,16,-17,230},"sequence2 step0 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,-12,15,16,-17,230},"sequence2 step0 actual output events");
e.expert(s,2,177,false);
eq(e.saved(s),new int[]{3,155,177,233,-12,15,16,-17,230},"sequence2 step1 saved");
eq(e.desired().parameters(),new int[]{3,155,177,233,-12,15,16,-17,230},"sequence2 step1 actual output events");
e.expert(s,10,0,false);
eq(e.saved(s),new int[]{3,155,177,233,-12,15,16,-17,230},"sequence2 step2 saved");
eq(e.desired().parameters(),new int[]{3,155,177,233,-12,15,16,-17,230},"sequence2 step2 actual output events");
}
{
UnifiedColorEngine e=new UnifiedColorEngine();
UnifiedColorEngine.Session s=e.bind(10,new int[]{3,211,222,233,-12,15,16,-17,230},UnifiedColorEngineTest.DEFAULTS);
e.expert(s,10,0,false);
e.expert(s,0,2,true);
eq(e.saved(s),new int[]{2,211,222,233,-12,15,16,-17,230},"sequence3 step0 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,-12,15,16,-17,230},"sequence3 step0 actual output events");
e.expert(s,4,25,false);
eq(e.saved(s),new int[]{2,211,222,233,25,15,16,-17,230},"sequence3 step1 saved");
eq(e.desired().parameters(),new int[]{3,211,222,233,25,15,16,-17,230},"sequence3 step1 actual output events");
e.expert(s,10,0,false);
eq(e.saved(s),new int[]{2,211,222,233,25,15,16,-17,230},"sequence3 step2 saved");
eq(e.desired().parameters(),new int[]{2,211,222,233,25,15,16,-17,230},"sequence3 step2 actual output events");
}
 System.out.println("PASS recorded native sequences=4 checks="+checks);
 }
}
