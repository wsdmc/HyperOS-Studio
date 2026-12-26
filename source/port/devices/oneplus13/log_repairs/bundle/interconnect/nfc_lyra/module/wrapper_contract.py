"""Semantic contracts for optional MiTouch initialization and wrapper flows."""

TAG = 'MiUnionNfcAdapter'
NFC_JAR = '/system_ext/framework/com.xiaomi.nfc.jar'
NFC_ADAPTER = 'com.xiaomi.nfc.MiNfcAdapter'
START_METHOD = 'startMtaIntent'
CANCEL_METHOD = 'cancelMtaIntent'
START_TIMEOUT_MS = 600000

INIT_MARKERS = (
    NFC_ADAPTER,
    START_METHOD,
    CANCEL_METHOD,
    'init: MiNfcAdapter loaded successfully',
    'init: MiNfcAdapter load failed: ',
)

ROLE_SUFFIXES = {
    '$object': ':Ljava/lang/Object;',
    '$start': ':Ljava/lang/reflect/Method;',
    '$cancel': ':Ljava/lang/reflect/Method;',
    '$context': ':Landroid/content/Context;',
    '$init': '(Landroid/content/Context;)V',
    '$oklog': '(Ljava/lang/String;Ljava/lang/String;)V',
    '$errorlog': '(Ljava/lang/String;Ljava/lang/String;)V',
}

OPERATIONS = {
    'init': {
        'descriptor': '(Landroid/content/Context;)V',
        'ok_message': 'init: MiNfcAdapter loaded successfully',
        'error_prefix': 'init: MiNfcAdapter load failed: ',
    },
    'start': {
        'descriptor': '()V',
        'method_role': '$start',
        'reflective_args': (('boxed_int', START_TIMEOUT_MS),),
        'allow_lazy_init': True,
        'allow_null_object_noop': False,
        'ok_message': 'startMtaIntent called successfully',
        'error_prefix': 'Failed to call startMtaIntent: ',
    },
    'cancel': {
        'descriptor': '()V',
        'method_role': '$cancel',
        'reflective_args': (),
        'allow_lazy_init': True,
        'allow_null_object_noop': True,
        'ok_message': 'cancelMtaIntent called successfully',
        'error_prefix': 'Failed to call cancelMtaIntent: ',
    },
}
