"""Stop reviewed MSA advertising payload collection before transport or queueing.

Semantic endpoint/caller/consumer witnesses are required before any file write.
Ordinary installation verification and generic networking are deliberately retained.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import Tree, Plan, require, annotations, _manifest_package

VERSION = 1
PROFILE = 'msa_privacy'
PACKAGE = 'com.miui.systemAdSolution'
STATE = '.privacy-msa-state.json'
CTX = 'Landroid/content/Context;'
STR = 'Ljava/lang/String;'
OBJ = 'Lorg/json/JSONObject;'
CALL = 'Lretrofit2/b;'
ASYNC = CALL+'->a(Lretrofit2/d;)V'
SYNC = CALL+'->a()Lretrofit2/q;'
BASE = 'Lcom/miui/bean/BaseClientInfo;'
BASE_CTOR = BASE+'-><init>('+CTX+')V'
BASE_JSON = BASE+'->toJson()'+STR
SPLASH = 'Lcom/miui/bean/SplashClientInfo;'
CONFIG = 'Lcom/miui/bean/SplashConfig;'
REQUEST = 'Lcom/miui/bean/SplashRequestConfig;'
VM = 'Lcom/miui/app/splashad/SplashViewManager;'
IDENTIFY_CB = 'Lcom/miui/zeus/auth/aidl/ICheckListener;'
IDENTIFY_FAIL = IDENTIFY_CB+'->onFailure('+STR+'I)V'


def endpoint(tree, path, params):
    return tree.one('endpoint_'+path, params=params, ret=CALL,
                    contains=('value = "'+path+'"', '.annotation runtime Lretrofit2/x/l;'))


def replace(plan, rule, method, code, locals_count, action):
    require(method.ret == 'V' and method.name != '<init>', rule+': void method required')
    plan.add(rule, method, f'.method {method.head}\n    .locals {locals_count}\n\n'
             + annotations(method.body)+code+'.end method', action)


def one_called(tree, rule, caller, **kwargs):
    choices = [m for m in tree.find(**kwargs) if m.identity in caller.calls]
    require(len(choices) == 1, rule+': expected one called witness')
    return choices[0]


def no_retry(method, rule):
    require(not re.search(r'->(?:schedule|postDelayed|execute|enqueue|sendMessage|submit)\(', method.body),
            rule+': failure consumer can schedule work; review required')


def make_plan(tree):
    p = Plan(tree)
    common = tree.one('common_client_info', strings=('deviceInfo', 'userInfo', 'applicationInfo'),
                      params=CTX, ret=OBJ, static=True)
    user = tree.one('common_user_info', owner=common.owner, params=CTX, ret=OBJ,
                    strings=('oaId', 'androidId', 'isPersonalizedAdEnabled', 'serviceProvider'))
    require(user.identity in common.calls, 'Common payload no longer includes reviewed user info')
    tree.one('base_user_info', owner='Lcom/miui/bean/BaseClientInfo$UserInfo;',
             name='<init>', params=CTX, ret='V', contains=('->mOaId:', '->mAndroidId:'))

    # One lower dispatcher is needed for the cache caller too. The VM stop also
    # prevents its unconditional post-dispatch timeout after synchronous failure.
    splash_a = endpoint(tree, 'getSplashScreenAds', STR+'Z'+STR*2+'Z'+STR)
    splash_b = endpoint(tree, 'u/systemSplashAds', splash_a.params)
    send = tree.one('splash_sender', params=CONFIG+STR+SPLASH+'Z', ret='V',
                    calls=(splash_a.identity, splash_b.identity, ASYNC,
                           SPLASH+'->toJson()'+STR))
    create = tree.one('splash_builder', owner=send.owner, params=CTX+STR+CONFIG,
                      ret=SPLASH, contains=('new-instance',))
    dispatch = tree.one('splash_dispatch', owner=send.owner, ret='V', static=False,
                        strings=('splashConfig is null', 'network is unreachable', 'transmitInfo'),
                        calls=(send.identity, create.identity))
    match = re.fullmatch(re.escape(STR)+'Ljava/util/HashMap;(L[^;]+;)', dispatch.params)
    require(match is not None, 'Splash callback prototype changed')
    splash_cb = match[1]
    fail_cb = tree.one('splash_failure_callback', owner=splash_cb, params='III', ret='V')
    fail = tree.one('splash_failure_helper', owner=send.owner, params=splash_cb+'I', ret='V',
                    calls=(fail_cb.identity,), contains=('if-eqz p1,', 'const/16 v0, -0x15'))
    require(fail.identity in dispatch.calls and 'const/16 p1, -0xa' in dispatch.body,
            'Splash native unavailable branch changed')
    require(fail.calls == {fail_cb.identity}, 'Splash failure helper acquired extra behavior')
    replace(p, 'splash_dispatch', dispatch,
            '    const/16 v0, -0xa\n\n'
            f'    invoke-direct {{p0, p3, v0}}, {fail.identity}\n\n    return-void\n',
            1, 'native-unavailable-before-splash-clientinfo')

    vm_request = tree.one('splash_view_request', owner=VM, params=STR+REQUEST, ret='V',
                          strings=('SPLASH_START_REQUEST_AD',), calls=(dispatch.identity,))
    vm_fail = tree.one('splash_view_failure', owner=VM, params=STR+'II', ret='V',
                       calls=(CONFIG+'->getDefaultImageDuration('+STR+')I',),
                       contains=('Ljava/util/concurrent/ScheduledFuture;->cancel(Z)Z',))
    delay = one_called(tree, 'splash_finish_delay', vm_fail, owner=VM, params='J', ret='V',
                       strings=('Delay dismiss',))
    notify = one_called(tree, 'splash_notify_failure', vm_fail, owner=VM, params='II', ret='V',
                        strings=('notifySplashAdFailed',))
    require('Ljava/util/concurrent/ScheduledExecutorService;->schedule(' in delay.body,
            'Splash default-image completion no longer schedules dismissal')
    no_retry(notify, 'Splash failure notification')
    cb_impl = tree.one('splash_callback_consumer', params='III', ret='V',
                       strings=('ad_failed_request_adinfo_faile',))
    bridge = one_called(tree, 'splash_failure_bridge', cb_impl, owner=VM,
                         params=VM+STR+'II', ret='V')
    forward = one_called(tree, 'splash_failure_forward', bridge, owner=VM,
                          params=STR+'II', ret='V', calls=(vm_fail.identity,))
    require(forward.calls == {vm_fail.identity}, 'Splash failure forward acquired side effects')
    require(bridge.static, 'Splash failure bridge changed')
    fields = re.findall(r'iput-object ([vp]\d+), p0, ('+re.escape(VM)+r'->[^\s]+)', vm_request.body)
    future = [f for reg, f in fields if reg == 'v0' and f.endswith(':Ljava/util/concurrent/Future;')]
    request = [f for reg, f in fields if reg == 'p2' and f.endswith(':'+REQUEST)]
    require(len(future) == len(request) == 1, 'Splash request state fields changed')
    require(vm_request.body.index(dispatch.identity) < vm_request.body.index('->schedule('),
            'Splash watchdog order changed; re-evaluate early completion')
    replace(p, 'splash_view_completion', vm_request,
            f'    const/4 v0, 0x0\n\n    iput-object v0, p0, {future[0]}\n\n'
            f'    iput-object p2, p0, {request[0]}\n\n'
            '    const/16 v0, -0xa\n\n    const/16 v1, -0x15\n\n'
            f'    invoke-direct {{p0, p1, v0, v1}}, {vm_fail.identity}\n\n    return-void\n',
            2, 'native-failure-dismissal-without-request-watchdog')
    cache_callers = [m for m in tree.find(calls=(dispatch.identity,)) if m.owner != VM]
    require(len(cache_callers) == 1 and cache_callers[0].params == STR
            and cache_callers[0].ret == 'V', 'Splash independent cache caller changed')

    precache_e = endpoint(tree, 'getCacheAssets', STR*3)
    precache = tree.one('splash_precache', owner=send.owner, params='', ret='V',
                        calls=(precache_e.identity, ASYNC,
                               'Lcom/miui/bean/PrecacheClientInfo;-><init>('+CTX+')V'))
    p.stub('splash_precache', precache)
    predict_e = endpoint(tree, 'splash/predict', STR*2)
    predict = tree.one('splash_predict', calls=(predict_e.identity, BASE_CTOR, BASE_JSON, ASYNC),
                       params='', ret='V', strings=('start request ad drop config',))
    p.stub('splash_predict', predict)

    desktop_e = endpoint(tree, 'post/v3', STR*2+'Z'+STR)
    desktop = tree.one('desktop_recommendation', calls=(desktop_e.identity, SYNC, common.identity),
                       params=CTX+STR+'Lcom/miui/bean/DesktopFolderInfo;',
                       ret='Lcom/miui/bean/internalPreinstall/DesktopRecommendAdResponse;', static=True,
                       strings=('APP_STORE_DESKTOPFOLDER', 'impRequests', 'context'))
    consumers = tree.find(calls=(desktop.identity,))
    require(len(consumers) == 2, 'Desktop V1/V2 consumer coverage changed')
    for consumer in consumers:
        require('response is Null' in consumer.strings and 'return-object' in consumer.body
                and re.search(re.escape(desktop.identity)+r'\s+move-result-object ([vp]\d+)\s+'
                              r'(?:const/4 [vp]\d+, 0x0\s+)?if-eqz \1,', consumer.body),
                'Desktop consumer no longer accepts a null response')
    p.stub('desktop_recommendation', desktop, 'null')

    identify_e = endpoint(tree, 'device/identify', STR)
    identify = tree.one('device_identify', calls=(identify_e.identity, ASYNC, user.identity),
                        params=STR+IDENTIFY_CB, ret='V', static=False,
                        strings=('sessionId', 'deviceInfo', 'context', 'A1'))
    tree.one('device_identify_native_failure', params=CALL+'Ljava/lang/Throwable;', ret='V',
             calls=(IDENTIFY_FAIL,), strings=('request failure:',), contains=('const/4 v0, 0x1',))
    tree.one('device_identify_binder_entry', params=STR+IDENTIFY_CB, ret='I', name='checkID',
             superclass='Lcom/miui/zeus/auth/aidl/ICheckIDService$Stub;')
    replace(p, 'device_identify', identify,
            '    if-eqz p2, :privacy_done\n\n    :privacy_try\n'
            '    const-string v0, "privacy collection disabled"\n\n    const/4 v1, 0x1\n\n'
            f'    invoke-interface {{p2, v0, v1}}, {IDENTIFY_FAIL}\n'
            '    :privacy_try_end\n'
            '    .catch Ljava/lang/Exception; {:privacy_try .. :privacy_try_end} :privacy_catch\n\n'
            '    goto :privacy_done\n\n    :privacy_catch\n    move-exception v0\n\n'
            '    :privacy_done\n    return-void\n', 2, 'complete-identify-failure-before-credentials')

    remote_e = endpoint(tree, 'remoteConfig', STR+'Z'+STR)
    remote = tree.one('desktop_remote_config', calls=(remote_e.identity, SYNC, common.identity),
                      params=CTX, ret='Lcom/miui/bean/NewCNCloudControlAdResponse;',
                      strings=('APP_STORE_DESKTOPFOLDER',))
    remote_consumer = tree.one('desktop_config_null_consumer', calls=(remote.identity,), params='',
                              ret=remote.ret, strings=('blockedCacheCloudControlConfig',))
    require(re.search(re.escape(remote.identity)+r'\s+move-result-object ([vp]\d+)\s+if-eqz \1,',
                      remote_consumer.body), 'Desktop configuration null consumer changed')
    p.stub('desktop_remote_config', remote, 'null')

    push_specs = [('push_config', 'brand/pushConfig', STR*2+'Z'+STR, ''),
                  ('install_reminder', 'app/installationPushReminder', STR*2+'Z'+STR, STR),
                  ('push_ads', 'push/getAds', STR*2+'Z'+STR, 'Z'),
                  ('retention_reminder', 'app/retentionPushReminder', STR*2, '')]
    push_methods = []
    for rule, path, args, prefix in push_specs:
        ep = endpoint(tree, path, args)
        method = tree.one(rule, calls=(ep.identity, ASYNC), ret='V', static=False,
                          strings=('PUSH_NOTIFICATION_V2',))
        callback = method.params[len(prefix):]
        require(method.params.startswith(prefix) and re.fullmatch(r'L[^;]+;', callback),
                rule+': callback prototype changed')
        require((common.identity if rule != 'push_ads' else user.identity) in method.calls,
                rule+': reviewed private payload builder absent')
        callback_fail = tree.one(rule+'_failure_api', owner=callback, params='I', ret='V')
        failure = tree.one(rule+'_native_failure', owner=method.owner, params='I', ret='V',
                           calls=(callback_fail.identity,), contains=('if-eqz',))
        callback_field = re.findall(r'iget-object [vp]\d+, p0, ('+re.escape(method.owner)
                                    +r'->[^\s]+:'+re.escape(callback)+r')', failure.body)
        require(len(callback_field) == 1, rule+': native callback storage changed')
        witness = tree.one(rule+'_failure_witness', params=CALL+'Ljava/lang/Throwable;', ret='V',
                           contains=('const/4 p2, -0x1', 'Ljava/net/SocketTimeoutException;'))
        bridge = one_called(tree, rule+'_failure_bridge', witness, owner=method.owner,
                             params=method.owner+'I', ret='V', calls=(failure.identity,))
        require(bridge.static, rule+': failure forwarding changed')
        register = 'p1' if not prefix else 'p2'
        require('iput-object '+register+', p0, '+callback_field[0] in method.body,
                rule+': request callback storage changed')
        replace(p, rule, method,
                f'    iput-object {register}, p0, {callback_field[0]}\n\n'
                '    const/4 v0, -0x1\n\n'
                f'    invoke-direct {{p0, v0}}, {failure.identity}\n\n    return-void\n',
                1, 'native-failure-before-notification-clientinfo')
        push_methods.append(method)
    require(len({m.owner for m in push_methods}) == 1, 'Push request dispatcher split; review required')
    # Consumers are local callbacks. Require their actual failure behavior rather
    # than assuming an error callback cannot retry or leave a busy flag set.
    push_callers = {m.identity: m for request in push_methods for m in tree.find(calls=(request.identity,))}
    require(len(push_callers) == 5, 'Push caller coverage changed')
    callback_owners = set()
    for caller in push_callers.values():
        for call in caller.calls:
            if '-><init>(' not in call or call not in tree.by_id:
                continue
            owner = tree.by_id[call].owner
            source = tree.files[tree.classes[owner][0]]
            if '.implements '+callback in source:
                callback_owners.add(owner)
    require(len(callback_owners) == 5, 'Push callback coverage changed')
    for owner in sorted(callback_owners):
        consumer = tree.one('push_failure_consumer', owner=owner, params='I', ret='V')
        no_retry(consumer, 'Push '+owner)

    for rule, args, params, marker in [
            ('splash_config', STR*4+'Z'+STR, 'Lcom/miui/track/SplashConfigTracker$RefreshOpportunity;',
             'cacheSplashConfigAsync'),
            ('splash_config_new_package', STR*4+'Z'+STR*2, CTX+STR,
             'mimo add new package cacheSplashConfigAsync')]:
        ep = endpoint(tree, 'brand/splashConfig', args)
        method = tree.one(rule, params=params, ret='V', strings=(marker,),
                          calls=(ep.identity, BASE_CTOR, BASE_JSON, ASYNC,
                                 BASE+'->setSystemSwitchSdkSplash(Ljava/util/List;)V'))
        p.stub(rule, method)

    mover_e = endpoint(tree, 'post/v3', STR*2)
    mover_work = tree.one('mover_ad_worker', name='run', params='', ret='V',
                          strings=('MI_MOVER', 'context'), calls=(mover_e.identity, SYNC, common.identity))
    worker_ctor = tree.one('mover_ad_worker_ctor', owner=mover_work.owner, name='<init>', ret='V')
    mover = tree.one('mover_ad_dispatch', params=CTX+'Ljava/util/List;', ret='V',
                     calls=(worker_ctor.identity,
                            'Ljava/util/concurrent/ExecutorService;->execute(Ljava/lang/Runnable;)V'))
    tree.one('mover_provider_entry', name='insert', ret='Landroid/net/Uri;',
             strings=('packageList', 'ChangePhoneContentProvider'), calls=(mover.identity,))
    p.stub('mover_ad_dispatch', mover)

    require(len(p.changes) == 14, 'MSA reviewed target count changed')
    require(all(not c['identity'].startswith('Lcom/xiaomi/onetrack/') for c in p.changes),
            'MSA targets overlap OneTrack SDK')
    p.notes.extend([
        'Fourteen methods stop fourteen reviewed ad request variants before client-info/credential collection; the splash VM completes native failure without scheduling its post-request watchdog.',
        'Desktop recommendation and remoteConfig return null through existing null consumers; splash/predict, precache and both splashConfig refreshes stop before retry-object construction. Existing local cached configuration and data are retained.',
        'Notification requests complete the existing failure(-1) callback. Device identify completes onFailure(message,1), null-safe and tolerant of a dead callback. No success or clean verdict is forged.',
        'MI_MOVER advertising dispatch stops before package-list concatenation and enqueue. Ordinary migration/install mechanisms are outside this method.',
        'Remaining privacy boundary: si/validation still sends OAID or Android-ID fallback plus installation verification metadata, and si/checkSign sends a download URL. Server acceptance of empty identifiers is unproven; signature authorization and ordinary installation behavior are preserved.',
        'Generic Retrofit/OkHttp, download/asset, push SDK and native library code are not globally disabled. This is not proof that all MSA collection or networking has stopped. Fresh-process static patch; no hot-patch or device-network claim.',
    ])
    return p


def _restore(tree, state, own_tree=True):
    require(isinstance(state, dict) and state.get('version') == VERSION
            and state.get('package') == PACKAGE and state.get('profile') == PROFILE,
            'MSA state identity mismatch')
    saved = state.get('changes')
    require(isinstance(saved, list) and saved, 'Empty MSA state')
    seen = set()
    restored = []
    try:
        for item in saved:
            require(isinstance(item, dict) and all(k in item for k in ('identity', 'file', 'before', 'after')),
                    'Malformed MSA state entry')
            ident = item['identity']
            require(isinstance(ident, str) and ident not in seen and ident in tree.by_id,
                    'Duplicate/missing MSA state method')
            seen.add(ident)
            method = tree.by_id[ident]
            require(method.path.relative_to(tree.root).as_posix() == item['file']
                    and method.text == item['after'], 'Patched MSA method no longer matches: '+ident)
            restored.append((method, method.text))
            tree.set_method_text(method, item['before'])
        plan = make_plan(tree)
        require(plan.changes == saved, 'MSA state no longer satisfies semantic rules')
        return plan
    finally:
        if not own_tree:
            for method, after_text in restored:
                tree.set_method_text(method, after_text)


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, 'MSA manifest package mismatch')
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_file = decoded / STATE
    if state_file.exists():
        plan = _restore(tree, json.loads(state_file.read_text(encoding='utf-8')), own_tree=own_tree)
        status = 'already-patched-verified'
    else:
        plan = make_plan(tree)
        edits = {}
        for item in plan.changes:
            method = tree.by_id[item['identity']]
            edits.setdefault(method.path, []).append((method.start, method.end, item['after']))
        for path, replacements in edits.items():
            content = tree.files[path]
            for start, end, replacement in sorted(replacements, reverse=True):
                content = content[:start]+replacement+content[end:]
            path.write_text(content, encoding='utf-8', newline='\n')
            if not own_tree:
                tree.update_file(path, content)
        state_file.write_text(json.dumps({'version': VERSION, 'package': PACKAGE, 'profile': PROFILE,
                                          'changes': plan.changes}, ensure_ascii=False, indent=2)+'\n',
                              encoding='utf-8')
        status = 'patched'
    files = sorted({c['file'] for c in plan.changes})
    dex = sorted({'classes.dex' if f.split('/')[0] == 'smali' else f.split('/')[0][6:]+'.dex'
                  for f in files})
    return {'profile': PROFILE, 'status': status, 'files': files, 'changed_entries': dex,
            'changes': [{k: v for k, v in c.items() if k not in ('before', 'after')} for c in plan.changes],
            'notes': plan.notes}
