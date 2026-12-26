"""Stop network self-registration while retaining SMS, satellite and job 2."""
import re
import sys
from patch_profiles import Plan, require, annotations
from privacy_ingress_support import check_contract, prepend, apply_module, witness

VERSION = 3
PROFILE = "registration-network"
PACKAGE = "com.xiaomi.registration"
STATE = ".privacy-registration-network-state.json"
TARGET_COUNT = 5
STR = "Ljava/lang/String;"
JOB = "Lcom/xiaomi/registration/autoregistration/RegistrationJobService;"
CELL = "Landroid/telephony/TelephonyManager;->getAllCellInfo()Ljava/util/List;"


def locate(tree):
    trigger = tree.one("telecom_data_trigger", params=STR, ret="V", static=False,
                       strings=("AutoReg_DataWork", "tryToRegister reason="))
    schedule = tree.one("telecom_data_schedule", owner=trigger.owner, ret="V", static=False,
                        strings=("AutoReg_DataWork", "scheduleRegistrationJob "), calls=(CELL,))
    require(schedule.identity in trigger.calls, "Network trigger no longer schedules its dedicated job")
    upload = tree.one("telecom_network_upload", name="run", params="", ret="V",
                      strings=("https://zzhc.vnet.cn", "http://typdm.tydevice.com?jsonstr="))
    job = tree.one("telecom_job", owner=JOB, name="onStartJob", params="Landroid/app/job/JobParameters;",
                   ret="Z", strings=("onStartJob job size = ", "WORK_BOOT_BOOTSTRAP"))
    sms = tree.one("telecom_preserve_sms", params="I" + STR, ret="V",
                   strings=("tryToRegister reason=",))
    satellite = tree.one("telecom_preserve_satellite", owner=trigger.owner, params="I", ret="V",
                         strings=("AutoReg_SatWork", "satellite send error"))
    thread_ctor = tree.one("telecom_thread_constructor", owner=upload.owner, name="<init>",
                           params="ILjava/lang/Object;Ljava/lang/Object;", ret="V")
    require(upload.super == "Ljava/lang/Thread;", "Network worker superclass changed")
    ctei_dispatch = tree.one("telecom_ctei_dispatch", params="I", ret="V", static=False,
                            strings=("register_regtime", "register_request_count", "Ctei_Work"))
    ctei_ctor = tree.one("telecom_ctei_constructor", owner=ctei_dispatch.owner, name="<init>",
                        ret="V", calls=(thread_ctor.identity, "Ljava/lang/Object;-><init>()V"))
    shared_dispatch = tree.one("telecom_preserve_shared_dispatch", ret="V", static=True,
                               strings=("ctei tryToRegister", "onHandleIntent workType="),
                               calls=(ctei_ctor.identity,))
    sms_terminal = tree.one("telecom_preserve_sms_terminal", name="run", params="", ret="V",
                           strings=("AutoReg_SmsSender", "Send SMS Error"),
                           calls=("Landroid/telephony/SmsManager;->sendDataMessage("
                                  "Ljava/lang/String;Ljava/lang/String;S[B"
                                  "Landroid/app/PendingIntent;Landroid/app/PendingIntent;)V",))
    completion = tree.one("telecom_preserve_job_completion", owner=JOB, params=STR * 2 + "Z", ret="V",
                          strings=("REG_ENTITY", "com.qualcomm.qti.action.AUTO_REGISTRATION"),
                          calls=("Landroid/app/job/JobService;->jobFinished(Landroid/app/job/JobParameters;Z)V",))
    failure = tree.one("telecom_preserve_ctei_failure", ret="V", params="Ljava/io/IOException;",
                       strings=("Ctei_RegistrationTask",), calls=(ctei_dispatch.identity,))
    ctei_alarm = tree.one("telecom_preserve_ctei_alarm", ret="V", static=True,
                          strings=("Ctei_Work", "startPeriodRegTriggered"))
    data_alarm = tree.one("telecom_preserve_data_alarm", owner=trigger.owner, params=STR + "J", ret="V",
                          strings=("AutoReg_Work", "scheduleAlarm "))
    secondary_schedule = tree.one("telecom_preserve_secondary_schedule", owner=trigger.owner,
                                   params="", ret="V", calls=(schedule.identity,
                                   "Landroid/app/job/JobScheduler;->getPendingJob(I)Landroid/app/job/JobInfo;",
                                   "Landroid/app/job/JobScheduler;->cancel(I)V"))
    ctei_reset = tree.one("telecom_preserve_ctei_reset", owner=ctei_alarm.owner, static=True, ret="V",
                          strings=("register_request_count",),
                          calls=("Landroid/content/SharedPreferences$Editor;->putInt(Ljava/lang/String;I)"
                                 "Landroid/content/SharedPreferences$Editor;",))
    require(ctei_reset.identity in ctei_dispatch.calls,
            "CTEI result handler no longer uses reviewed retry reset")
    job_callback = tree.one("telecom_preserve_callback", params=STR * 2 + "Z", ret="V",
                            calls=("Landroid/os/Handler;->post(Ljava/lang/Runnable;)Z",))
    completion_bridge = tree.one("telecom_preserve_completion_bridge", owner=JOB, static=True,
                                 calls=(completion.identity,))
    completion_task = tree.one("telecom_preserve_completion_task", name="run", params="", ret="V",
                               calls=(completion_bridge.identity,))
    completion_ctor = tree.one("telecom_preserve_completion_constructor", owner=completion_task.owner,
                               name="<init>", ret="V", params=JOB + "Z" + STR * 2)
    require(completion_ctor.identity in job_callback.calls, "Job callback routing changed")
    receiver = tree.one("telecom_preserve_receiver", name="onReceive", params="Landroid/content/Context;Landroid/content/Intent;",
                        ret="V", strings=("com.qualcomm.qti.action.AUTO_REGISTRATION",
                                          "miui.intent.action.CTEI_AUTO_REGISTRATION_RETRY"))
    launchers = tree.find(calls=(thread_ctor.identity,))
    require(len(launchers) == 3 and ctei_ctor in launchers,
            "Network worker acquired an unreviewed caller")
    launchers = sorted((m for m in launchers if m != ctei_ctor), key=lambda m: m.params)
    require(len(launchers) == 2 and launchers[0].params == "" and launchers[1].params == STR,
            "Network launcher prototypes changed")
    require(len(tree.find(calls=(ctei_ctor.identity,))) == 1,
            "CTEI constructor acquired an unreviewed caller")
    require(not any("SmsManager;->send" in call for m in (trigger, schedule, upload)
                    for call in m.calls), "Network target has acquired shared SMS sending")
    return [trigger, schedule, upload, job, ctei_ctor], [sms, satellite, sms_terminal,
              shared_dispatch, thread_ctor, ctei_dispatch, completion, failure, ctei_alarm,
              data_alarm, job_callback, completion_bridge, completion_task, completion_ctor,
              receiver, *launchers, secondary_schedule, ctei_reset]


def failure_worker(method, constructor, ctei_callback):
    def field(op, parameter, kind):
        found = re.findall(r"\b" + op + r" " + parameter + r", p0, ("
                           + re.escape(method.owner) + r"->[^\s:]+:" + re.escape(kind) + r")", constructor.body)
        require(len(found) == 1, "Network worker field binding changed")
        return found[0]
    mode = field("iput", "p1", "I")
    callback = field("iput-object", "p2", "Ljava/lang/Object;")
    raw = field("iput-object", "p3", "Ljava/lang/Object;")
    calls = [c for c in method.calls if c.endswith("(" + STR * 2 + "Z)V")]
    require(len(calls) == 1, "Network result callback is ambiguous")
    result = calls[0]
    owner = result.split("->")[0]
    code = (f"    iget v0, p0, {mode}\n"
            f"    iget-object v1, p0, {callback}\n"
            "    if-nez v0, :privacy_ctei_failure\n"
            f"    iget-object v2, p0, {raw}\n"
            "    check-cast v2, Ljava/lang/String;\n"
            f"    check-cast v1, {owner}\n"
            "    const/4 v0, 0x0\n    const/4 v3, 0x0\n"
            f"    invoke-virtual {{v1, v2, v3, v0}}, {result}\n"
            "    return-void\n\n    :privacy_ctei_failure\n"
            f"    check-cast v1, {ctei_callback.owner}\n"
            "    const/4 v0, 0x3\n"
            f"    invoke-virtual {{v1, v0}}, {ctei_callback.identity}\n"
            "    return-void\n")
    return f".method {method.head}\n    .locals 4\n\n" + annotations(method.body) + code + ".end method"


def cut_ctei_constructor(method, thread_ctor):
    # Retain superclass initialization and the controller field. Remove only
    # the reviewed contiguous new Thread(mode=1,callback=this,context) block.
    pattern = (r"^[ \t]*new-instance (?P<obj>[vp]\d+), " + re.escape(thread_ctor.owner)
               + r"\s+const/4 (?P<mode>[vp]\d+), 0x1\s+"
               + r"invoke-direct \{(?P=obj), (?P=mode), p0, p2\}, "
               + re.escape(thread_ctor.identity)
               + r"\s+invoke-virtual \{(?P=obj)\}, Ljava/lang/Thread;->start\(\)V[ \t]*$")
    matches = list(re.finditer(pattern, method.text, re.M))
    require(len(matches) == 1, "CTEI thread launch sequence changed")
    found = matches[0]
    require(method.text[:found.start()].count("Ljava/lang/Object;-><init>()V") == 1,
            "CTEI constructor superclass order changed")
    return method.text[:found.start()] + "    nop" + method.text[found.end():]


def job_prefix():
    return ("    move-object/from16 v2, p1\n"
            "    if-eqz v2, :privacy_ingress_original\n"
            "    invoke-virtual {v2}, Landroid/app/job/JobParameters;->getJobId()I\n"
            "    move-result v0\n    const/4 v1, 0x1\n"
            "    if-ne v0, v1, :privacy_ingress_original\n"
            "    const/4 v0, 0x0\n    return v0\n")


def build(tree):
    methods, preserved = locate(tree)
    check_contract("registration_network", methods + preserved)
    plan = Plan(tree)
    for key, method in zip(("telecom_data_trigger", "telecom_data_schedule"), methods[:2]):
        plan.stub(key, method)
    plan.add("telecom_upload", methods[2], failure_worker(methods[2], preserved[4], preserved[5]),
             "complete-network-worker-with-original-failure-result")
    plan.add("telecom_job", methods[3], prepend(methods[3], job_prefix()), "stop-only-network-job-1")
    plan.add("telecom_ctei_launch", methods[4], cut_ctei_constructor(methods[4], preserved[4]),
             "stop-dedicated-ctei-thread-before-collection")
    plan.witnesses = [witness(method) for method in preserved]
    plan.notes = [
        "Explicit network-registration scope: the DataWork trigger and job scheduling "
        "stop before device/cell collection; JobService rejects only jobId 1 with false. "
        "JobId 2 bootstrap and all other original job paths remain unchanged.",
        "The reviewed upload Thread contains only ZZHC HTTP and CTEI HTTP branches. "
        "It returns original failure outcomes before encoding/collection: ZZHC callback "
        "receives the existing raw payload, null response and false; CTEI receives 3 "
        "as on IOException. No HTTP call or fabricated success state is introduced. Independent CTEI "
        "launch is removed from its dedicated constructor after superclass initialization.",
        "SMS and satellite registration entries, the actual SmsManager sendDataMessage "
        "terminal, the complete shared dispatch method, CTEI result handler, Thread "
        "constructor and JobService completion path are retained as exact witnesses. "
        "A residual failure can schedule the original delayed retry (ZZHC one hour; "
        "CTEI thirty minutes or twenty-four hours), whose entry is intercepted. "
        "No immediate worker retry loop is introduced. "
        "This profile targets a fresh process after APK replacement; it is not a hot "
        "patch of an already running network worker. Existing pending data is not erased.",
    ]
    return plan


def apply(decoded):
    return apply_module(sys.modules[__name__], decoded)
