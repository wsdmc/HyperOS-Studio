package local.mio.coloroswalletcompat

import java.lang.reflect.Modifier
import java.lang.reflect.Method

/** Ordinary reflection with unique overload matching; never installs runtime hooks. */
internal object Reflect {
    private fun boxed(type:Class<*>):Class<*> = when(type) {
        java.lang.Integer.TYPE -> java.lang.Integer::class.java
        java.lang.Boolean.TYPE -> java.lang.Boolean::class.java
        java.lang.Long.TYPE -> java.lang.Long::class.java
        java.lang.Byte.TYPE -> java.lang.Byte::class.java
        java.lang.Short.TYPE -> java.lang.Short::class.java
        java.lang.Character.TYPE -> java.lang.Character::class.java
        java.lang.Float.TYPE -> java.lang.Float::class.java
        java.lang.Double.TYPE -> java.lang.Double::class.java
        else -> type
    }
    private fun matches(types:Array<Class<*>>,args:Array<out Any?>):Boolean = types.size==args.size && types.indices.all { i -> if(args[i]==null) !types[i].isPrimitive else boxed(types[i]).isInstance(args[i]) }
    private fun method(type:Class<*>,name:String,args:Array<out Any?>,static:Boolean):Method {
        var current:Class<*>?=type
        val seen=linkedMapOf<String,Method>()
        while(current!=null) {
            current.declaredMethods.filter { it.name==name && Modifier.isStatic(it.modifiers)==static && matches(it.parameterTypes,args) }.forEach { method ->
                val key=method.parameterTypes.joinToString { it.name }
                if(key !in seen) seen[key]=method
            }
            current=current.superclass
        }
        check(seen.size==1) { "Ambiguous/missing method ${type.name}#$name/${args.size}: ${seen.size}" }
        return seen.values.single().also { it.isAccessible=true }
    }
    private fun field(type:Class<*>,name:String):java.lang.reflect.Field {
        var current:Class<*>?=type
        while(current!=null) {
            val item=current.declaredFields.firstOrNull { it.name==name }
            if(item!=null) return item.also { it.isAccessible=true }
            current=current.superclass
        }
        throw NoSuchFieldException("${type.name}#$name")
    }
    fun findClass(name:String,loader:ClassLoader?):Class<*> = Class.forName(name,false,loader ?: NfcRuntime::class.java.classLoader)
    fun findClassIfExists(name:String,loader:ClassLoader?):Class<*>? = try { findClass(name,loader) } catch(e:ClassNotFoundException) { null }
    fun getObjectField(value:Any?,name:String):Any = field(value!!.javaClass,name).get(value) ?: throw IllegalStateException("Null field $name")
    fun getStaticObjectField(type:Class<*>,name:String):Any? = field(type,name).get(null)
    fun getIntField(value:Any,name:String):Int = field(value.javaClass,name).getInt(value)
    fun setIntField(value:Any,name:String,result:Int) = field(value.javaClass,name).setInt(value,result)
    fun callMethod(value:Any?,name:String,vararg args:Any?):Any? = method(value!!.javaClass,name,args,false).invoke(value,*args)
    fun callStaticMethod(type:Class<*>,name:String,vararg args:Any?):Any? = method(type,name,args,true).invoke(null,*args)
    fun newInstance(type:Class<*>,vararg args:Any?):Any {
        val matches=type.declaredConstructors.filter { matches(it.parameterTypes,args) }
        check(matches.size==1) { "Ambiguous/missing constructor ${type.name}" }
        return matches.single().also { it.isAccessible=true }.newInstance(*args)
    }
    fun requireMethod(value:Any,name:String,vararg types:Class<*>) {
        var current:Class<*>?=value.javaClass
        while(current!=null) {
            if(current.declaredMethods.any { it.name==name && it.parameterTypes.contentEquals(types) }) return
            current=current.superclass
        }
        throw NoSuchMethodException("${value.javaClass.name}#$name")
    }
}
internal object NativeLog {
    fun log(message:Any?) { android.util.Log.i("ColorOSWalletNative",message.toString()) }
}
