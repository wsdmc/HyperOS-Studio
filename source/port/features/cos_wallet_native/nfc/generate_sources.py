from pathlib import Path
import re, difflib, argparse, shutil, os
BASE=Path(__file__).resolve().parent
UPSTREAM=Path(os.environ.get('COS_WALLET_NFC_UPSTREAM',str(BASE/'upstream-src'))).resolve(strict=True)
def between(text,start,end):
    return text[text.index(start):text.index(end)]
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=BASE/'src');args=parser.parse_args();destination=args.output;destination.mkdir(parents=True,exist_ok=True)
    if destination.resolve()!=(BASE/'src').resolve():shutil.copyfile(BASE/'src/Reflect.kt',destination/'Reflect.kt')
    source=(UPSTREAM/'HookEntry.kt').read_text()
    imports='\n'.join(x for x in source[:source.index('/**')].splitlines() if 'de.robv.' not in x)
    companion=between(source,'    private companion object {','    override fun initZygote')
    runtime=between(source,'    private fun callExactMethod(', '    /**\n     * Android\'s parsed off-host')
    runtime+=between(source,'    private fun applyFinShellOffHostSecureElement(', '    /**\n     * FinShell already has')
    runtime+=between(source,'    private fun installNfcBridgeIfReady(', '    /**\n     * HyperOS 4 kept DefaultPaymentSettings')
    runtime+=(BASE/'preflight.kt.fragment').read_text()
    runtime+='    private fun isColorOsWalletMode(context: Context): Boolean = true\n'
    companion=companion[:companion.index('        @Volatile\n        var moduleApkPath')] + '        val OFF_HOST_WALLET_PACKAGES = setOf(FIN_SHELL_PACKAGE, \"com.heytap.tas\")\n    }\n'
    companion=companion.replace('private companion object','companion object')
    companion=companion[:companion.rindex('    }')]+(BASE/'entrypoints.kt.fragment').read_text()+'    }\n'
    companion=re.sub(r'        const val (?:ONEPLUS13_MODEL|ONEPLUS13_OFFICIAL_OTA|TRANSIT_REQUEST_PATH|OPLUS_FRAMEWORK_CALLBACK_CLASS|EMBEDDED_OPLUS_FRAMEWORK_ASSET|EMBEDDED_OPLUS_FRAMEWORK_SHA256|MISSING_NFC_PAYMENT_FRAGMENT|WORKING_NFC_PAYMENT_FRAGMENT) =[^\n]*(?:\n            \"[^\n]*\")?\n', '', companion)
    runtime=runtime.replace('            ColorOsAccessCardBridge(', '            preflight(service, classLoader)\n            ColorOsAccessCardBridge(')
    runtime=runtime.replace('runCatching { fixedWalletPolicy.install() }','runCatching { policyRef = fixedWalletPolicy; fixedWalletPolicy.install() }')
    runtime=runtime.replace('            val accessConfig = readTransitConfig(resolveAccessProfile())', '            val accessConfig = readTransitConfig(resolveAccessProfile())\n            if (baseConfig == null || accessConfig == null) {\n                XposedBridge.log("$TAG: access-card RF unavailable: original/selected transit profile missing; no RF mutation")\n                return\n            }')
    a=runtime.index('            if (accessConfig != null) {')
    b=runtime.index("            // ColorOS' official non-DH/eSE branch",a)
    runtime=runtime[:a]+'            if (!applyTransitConfig(accessConfig)) {\n                XposedBridge.log("$TAG: access-card profile rejected; RF mutation stopped")\n                return\n            }\n\n'+runtime[b:]
    out=imports+'\nclass NfcRuntime {\n'+companion+runtime+'}\n'
    out=out.replace('HookEntry','NfcRuntime').replace('XposedHelpers','Reflect').replace('XposedBridge.log','NativeLog.log')
    (destination/'NfcRuntime.kt').write_text(out)
    policy=(UPSTREAM/'FixedWalletPolicy.kt').read_text()
    begin=policy.index('        // These callbacks occur after PM scanning')
    end=policy.index('        schedule("install")',begin)
    policy=policy[:begin]+'        // Native DEX callbacks call policyEvent after stock methods return.\n'+policy[end:]
    policy='\n'.join(x for x in policy.splitlines() if 'import de.robv.' not in x)+'\n'
    policy=policy.replace('private fun schedule(', 'fun schedule(').replace('XposedHelpers','Reflect').replace('XposedBridge.log','NativeLog.log')
    (destination/'FixedWalletPolicy.kt').write_text(policy)
    (destination.parent/'SOURCE-CHANGES.patch').write_text(''.join(difflib.unified_diff(source.splitlines(True),out.splitlines(True),fromfile='upstream/HookEntry.kt',tofile='src/NfcRuntime.kt'))+''.join(difflib.unified_diff((UPSTREAM/'FixedWalletPolicy.kt').read_text().splitlines(True),policy.splitlines(True),fromfile='upstream/FixedWalletPolicy.kt',tofile='src/FixedWalletPolicy.kt')))
if __name__=='__main__':main()
