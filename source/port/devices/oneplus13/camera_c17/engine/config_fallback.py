"""Explicit, configuration-only OP13 fallback; never donor binaries/calibration."""
import json

class ConfigFallback:
    def __init__(self,rom,assets):
        self.rom=rom;self.root=rom.root;self.assets=assets;self.used={}
        index=assets/'op13_config_fallback/manifest.json'
        self.files=json.loads(index.read_text('utf-8'))['files'] if index.is_file() else {}

    def find(self,rel):
        source=self.rom.find(rel)
        if source:return source
        # This encrypted file also contains zoom ranges, physical IDs and
        # supported resolutions. Never replace a 13T topology with OP13.
        if rel.startswith(('odm/etc/camera/','vendor/etc/camera/')):return None
        # Only curated config paths. No binaries, camera ID or calibration data.
        if rel not in self.files:return None
        source=self.assets/'op13_config_fallback'/rel
        if not source.is_file():return None
        self.used[rel]=dict(source=str(source),original_source=self.files[rel],
            reason='本机原厂缺件，使用一加13配置实验兜底；不是本机硬件能力证明')
        return source

    def find_any(self,paths):
        # A real product copy must beat an OP13 my_product fallback.
        for rel in paths:
            source=self.rom.find(rel)
            if source:return source
        for rel in paths:
            source=self.find(rel)
            if source:return source
        return None

    def properties(self):return self.rom.properties()

    def report(self):
        return dict(files=self.used,experimental=bool(self.used),
            note='仅缺失文件兜底；现有但无法解析的配置不静默替换。未复制 HAL、传感器列表或标定。')
