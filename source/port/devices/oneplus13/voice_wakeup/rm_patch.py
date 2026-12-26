"""Append the reviewed mono CUSTOM1 streams to each current ROM RM. No writes."""
from __future__ import annotations
import copy
import re
import xml.etree.ElementTree as ET
import xml.parsers.expat

TARGET_UUIDS = ("61696d69-30f2-11e6-b0ac-40a8f03d3f1b", "61696d69-30f2-11e6-b0ac-40a8f03d3f1d")
FIRST_STAGE = {
    "module_type": "CUSTOM1",
    "load_sound_model_ids": "0xC0000008, 0x0800104C",
    "custom_config_ids": "0xC0000008, 0x08001049",
    "buffering_config_ids": "0xC0000008, 0x08001044",
    "engine_reset_ids": "0xC0000008, 0x08001051",
}

class Unsupported(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise Unsupported(message)


def parse_xml(text: str, label: str) -> ET.Element:
    require("<!DOCTYPE" not in text.upper() and "<!ENTITY" not in text.upper(),
            f"unsupported XML declarations: {label}")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise Unsupported(f"invalid XML {label}: {exc}") from exc
    require(root.tag == "resource_manager_info", f"unsupported RM root: {root.tag}")
    return root


def params(node: ET.Element) -> dict[str, str]:
    result: dict[str, str] = {}
    for child in node.findall("param"):
        require(bool(child.attrib), "empty param element")
        for key, value in child.attrib.items():
            require(key not in result, f"duplicate param key: {key}")
            result[key] = value
    require(all(child.tag == "param" and not list(child) and not (child.text or "").strip()
                for child in node.findall("param")), "unsupported nested parameter content")
    return result


def normalize(node: ET.Element):
    attributes = []
    for key, value in node.attrib.items():
        if key.endswith("_ids"):
            try:
                value = ",".join(str(int(part.strip(), 0)) for part in value.split(","))
            except ValueError:
                pass
        elif key == "vendor_uuid":
            value = value.lower()
        attributes.append((key, value))
    return (node.tag, tuple(sorted(attributes)), (node.text or "").strip(),
            tuple(normalize(child) for child in node))


def unique_child(parent: ET.Element, tag: str) -> ET.Element:
    found = parent.findall(tag)
    require(len(found) == 1, f"expected one {tag}, found {len(found)}")
    return found[0]


def sound_trigger_parent(root: ET.Element) -> ET.Element:
    found = root.findall(".//sound_trigger_platform_info")
    require(len(found) == 1 and found[0] in list(root),
            "sound_trigger_platform_info must be a unique direct RM child")
    return found[0]


def vui_parent(root: ET.Element) -> ET.Element:
    found = root.findall(".//vui_platform_info")
    require(len(found) == 1 and found[0] in list(sound_trigger_parent(root)),
            "vui_platform_info must be a unique direct sound_trigger_platform_info child")
    return found[0]


def capture_profiles(root: ET.Element) -> dict[str, ET.Element]:
    platform = sound_trigger_parent(root)
    lists = root.findall(".//capture_profile_list")
    require(len(lists) == 1 and lists[0] in list(platform),
            "capture_profile_list must be a unique direct sound_trigger_platform_info child")
    profiles = {}
    for profile in lists[0]:
        require(profile.tag == "capture_profile", "unknown capture_profile_list child")
        name = profile.get("name", "")
        require(name and name not in profiles, f"missing/duplicate capture profile: {name}")
        profiles[name] = profile
    require(set(root.iter("capture_profile")) == set(profiles.values()),
            "capture_profile found outside capture_profile_list")
    return profiles


def stream_structure(node: ET.Element, custom=False) -> ET.Element:
    require(not node.attrib and all(child.tag in ("name", "param", "operating_modes", "sound_model_info")
            for child in node), "unsupported stream_config structure")
    name = unique_child(node, "name")
    require(not name.attrib and not list(name) and bool((name.text or "").strip()), "invalid stream name")
    model = unique_child(node, "sound_model_info")
    require(not model.attrib and all(child.tag in ("first_stage_module_params", "arm_ss_module_params")
            for child in model), "unsupported sound_model_info structure")
    if custom:
        require(all(child.tag == "first_stage_module_params" for child in model),
                "unsupported CUSTOM1 second-stage structure")
    for stage in model:
        require(not stage.attrib and all(child.tag == "param" for child in stage),
                "unsupported stage structure")
        params(stage)
    modes = unique_child(node, "operating_modes")
    require(not modes.attrib and len(modes) == 3 and
            {mode.tag for mode in modes} == {"low_power", "high_performance", "high_performance_and_charging"},
            "unsupported or duplicate operating modes")
    for mode in modes:
        require(not list(mode) and not (mode.text or "").strip() and
                set(mode.attrib) == {"capture_profile_handset", "capture_profile_headset"},
                "unsupported operating-mode fields")
    return model


def first_stage(node: ET.Element) -> ET.Element:
    return unique_child(unique_child(node, "sound_model_info"), "first_stage_module_params")


def get_streams(root: ET.Element) -> dict[str, ET.Element]:
    parent = vui_parent(root)
    direct = parent.findall("stream_config")
    require(parent.findall(".//stream_config") == direct, "nested VUI stream_config is unsupported")
    for node in root.iter("stream_config"):
        if node not in direct:
            require(params(node).get("vendor_uuid", "").lower() not in TARGET_UUIDS,
                    "target UUID found outside VUI parent")
    result = {}
    for node in direct:
        values = params(node)
        uuid = values.get("vendor_uuid", "").lower()
        require(bool(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", uuid)),
                "invalid/missing stream vendor_uuid")
        require(uuid not in result, f"duplicate stream vendor_uuid: {uuid}")
        result[uuid] = node
    return result


def validate_reference(root: ET.Element) -> ET.Element:
    streams = get_streams(root)
    candidates = []
    for uuid, node in streams.items():
        if uuid in TARGET_UUIDS:
            continue
        values = params(node)
        modules = [params(stage).get("module_type") for stage in
                   node.findall("./sound_model_info/first_stage_module_params")]
        if values.get("interface_plugin_lib") == "libcustomva_intf.so" and "CUSTOM1" in modules and \
                values.get("sample_rate") == "16000" and values.get("bit_width") == "16" and \
                values.get("out_channels") == "1":
            candidates.append(node)
    require(len(candidates) == 1, f"expected unique mono CUSTOM1 reference, found {len(candidates)}")
    reference = candidates[0]
    stream_structure(reference, custom=True)
    values = params(reference)
    known = {"vendor_uuid", "interface_plugin_lib", "merge_first_stage_sound_models", "capture_keyword",
             "client_capture_read_delay", "pre_roll_duration", "kw_start_tolerance", "kw_end_tolerance",
             "data_before_kw_start", "data_after_kw_end", "sample_rate", "bit_width", "out_channels"}
    require(set(values) in (known, known | {"detection_property_list"}), "reference stream keys changed")
    for key, expected in {
        "merge_first_stage_sound_models": "false", "capture_keyword": "2000",
        "client_capture_read_delay": "2000", "pre_roll_duration": "500",
        "kw_start_tolerance": "360000", "kw_end_tolerance": "240000",
        "data_before_kw_start": "360000", "data_after_kw_end": "480000",
    }.items():
        require(values.get(key) == expected, f"reference {key} changed: {values.get(key)!r}")
    require(not values.get("detection_property_list", "").strip(),
            "reference detection properties changed; re-audit required")
    actual = params(first_stage(reference))
    require(set(actual) == set(FIRST_STAGE), "reference first-stage keys changed")
    for key, expected in FIRST_STAGE.items():
        if key.endswith("_ids"):
            require(parameter_pair(actual[key], key) == parameter_pair(expected, key),
                    f"reference {key} changed: {actual[key]}")
        else:
            require(actual[key] == expected, f"reference {key} changed: {actual[key]}")
    profiles = capture_profiles(root)
    for mode in unique_child(reference, "operating_modes"):
        for profile in mode.attrib.values():
            require(profile in profiles, f"undefined capture profile: {profile}")
    return reference


def parameter_pair(value: str, key: str) -> tuple[int, int]:
    try:
        pair = tuple(int(part.strip(), 0) for part in value.split(","))
    except ValueError as exc:
        raise Unsupported(f"invalid parameter pair {key}") from exc
    require(len(pair) == 2 and all(0 <= item <= 0xffffffff for item in pair),
            f"invalid parameter pair {key}")
    return pair


def clone_stream(reference: ET.Element, uuid: str) -> ET.Element:
    node = copy.deepcopy(reference)
    for field in node.findall("param"):
        if "vendor_uuid" in field.attrib:
            field.set("vendor_uuid", uuid)
    first = first_stage(node)
    for field in list(first):
        if "custom_config_ids" in field.attrib:
            require(len(field.attrib) == 1, "custom_config_ids shares param with another key")
            first.remove(field)
    return node


def expected_rm(source_text: str) -> tuple[str, str]:
    root = parse_xml(source_text, "SOURCE_RM")
    reference = validate_reference(root)
    validate_qc_rm(source_text.encode("utf8"))
    streams = get_streams(root)
    present = [uuid for uuid in TARGET_UUIDS if uuid in streams]
    require(len(present) in (0, len(TARGET_UUIDS)), "partial SOURCE_RM: only one target UUID")
    if present:
        for uuid in TARGET_UUIDS:
            require(normalize(streams[uuid]) == normalize(clone_stream(reference, uuid)),
                    f"existing target UUID has conflicting contract: {uuid}")
        return source_text, "source_already_complete"
    # Expat locates the actual closing element, ignoring comments containing XML text.
    closing = []
    parser = xml.parsers.expat.ParserCreate()
    def end_element(name):
        if name == "vui_platform_info":
            closing.append(parser.CurrentByteIndex)
    parser.EndElementHandler = end_element
    encoded = source_text.encode("utf8")
    parser.Parse(encoded, True)
    require(len(closing) == 1, "vui closing tag not unique")
    blocks = []
    for uuid in TARGET_UUIDS:
        new = clone_stream(reference, uuid)
        ET.indent(new, space="    ", level=3)
        blocks.append("            " + ET.tostring(new, encoding="unicode").strip())
    marker = "<!-- XiaoAI voice wakeup: scoped mono CUSTOM1 stream compatibility -->"
    insert = "\n            " + marker + "\n" + "\n".join(blocks) + "\n        "
    start = len(encoded[:closing[0]].decode("utf8"))
    after = source_text[:start] + insert + source_text[start:]
    validate_rm(after, source_text)
    return after, "append_two_streams"


def validate_rm(candidate_text: str, source_text: str) -> dict:
    source = parse_xml(source_text, "SOURCE_RM")
    candidate = parse_xml(candidate_text, "CANDIDATE_RM")
    reference = validate_reference(source)
    validate_reference(candidate)
    before = get_streams(source)
    after = get_streams(candidate)
    qc_contract = validate_qc_rm(candidate_text.encode('utf8'))
    source_present = [u for u in TARGET_UUIDS if u in before]
    require(len(source_present) in (0, len(TARGET_UUIDS)), "partial SOURCE_RM")
    for uuid in TARGET_UUIDS:
        require(uuid in after, f"candidate UUID missing: {uuid}")
        require(normalize(after[uuid]) == normalize(clone_stream(reference, uuid)),
                f"candidate stream differs from audited clone: {uuid}")
        if uuid in before:
            require(normalize(before[uuid]) == normalize(clone_stream(reference, uuid)),
                    f"source target UUID conflicts: {uuid}")
    for tree in (source, candidate):
        parent = vui_parent(tree)
        for child in list(parent):
            if child.tag == "stream_config" and params(child).get("vendor_uuid", "").lower() in TARGET_UUIDS:
                parent.remove(child)
    require(normalize(source) == normalize(candidate), "unrelated RM nodes changed")
    return {"uuids": list(TARGET_UUIDS), "original_nodes_preserved": True,
            "module": "CUSTOM1", "enum": 102, "output": {"rate": 16000, "width": 16, "channels": 1},
            "custom_config_ids": "omitted in the reviewed compatibility streams",
            "detection_marker_0x10005_added": False, "current_qc_contract": qc_contract}



# The fixed application uses the original native QC PDK route. Validate that
# route in the current RM; never transplant an old QC stanza.
QC_UUID='68ab2d40-e860-11e3-95ef-0002a5d5c51b'
QC_FIRST={'load_sound_model_ids':'0xC0000008, 0x0800124E',
       'unload_sound_model_ids':'0xC0000008, 0x08001250',
       'wakeup_config_ids':'0xC0000008, 0x08001049',
       'buffering_config_ids':'0xC0000008, 0x0800124F',
       'engine_per_model_reset_ids':'0xC0000008, 0x080014ED'}

def validate_qc_rm(data):
    tree = parse_xml(data.decode('utf8'), 'QC_RM')
    streams = get_streams(tree)
    require(QC_UUID in streams, 'Current RM is missing the QC PDK stream')
    qc = streams[QC_UUID]
    model = stream_structure(qc)
    p = params(qc)
    require(qc.findtext('name') == 'QC_VOICE_UI', 'QC stream name changed')
    known = {'vendor_uuid', 'merge_first_stage_sound_models', 'detection_property_list',
             'pdk_first_stage_max_engine_count', 'enable_concurrent_event_capture', 'capture_keyword',
             'client_capture_read_delay', 'pre_roll_duration', 'kw_start_tolerance', 'kw_end_tolerance',
             'data_before_kw_start', 'data_after_kw_end', 'sample_rate', 'bit_width', 'out_channels'}
    require(set(p) <= known, 'QC stream keys changed or non-native interface selected')
    for key, value in {'merge_first_stage_sound_models': 'false', 'pdk_first_stage_max_engine_count': '1',
                       'enable_concurrent_event_capture': 'true', 'sample_rate': '16000',
                       'bit_width': '16', 'out_channels': '1', 'capture_keyword': '2000',
                       'client_capture_read_delay': '2000', 'pre_roll_duration': '500'}.items():
        require(p.get(key) == value, f'QC {key}: expected {value}, got {p.get(key)}')
    require(not p.get('detection_property_list', '').strip(), 'QC detection properties changed')
    stages = [params(e) for e in model.findall('first_stage_module_params')]
    require(len(stages) == 2 and {stage.get('module_type') for stage in stages} == {'GMM', 'PDK'},
            'unsupported or duplicate QC first stages')
    pdk = next(stage for stage in stages if stage['module_type'] == 'PDK')
    require(set(pdk) == set(QC_FIRST) | {'module_type'}, 'PDK parameter keys changed')
    for key, value in QC_FIRST.items():
        require(parameter_pair(pdk[key], key) == parameter_pair(value, key), 'wrong PDK ' + key)
    arm = [params(e) for e in model.findall('arm_ss_module_params')]
    ids = []
    for stage in arm:
        require(set(stage) == {'sm_detection_type', 'sm_id', 'module_lib', 'sample_rate', 'bit_width', 'channel_count'},
                'unsupported QC second-stage fields')
        try:
            ids.append(int(stage['sm_id'], 0))
        except ValueError as exc:
            raise Unsupported('invalid QC second-stage sm_id') from exc
    require(len(ids) == len(set(ids)) and set(ids) == {2, 4, 8, 64},
            'unsupported or duplicate QC second stages')
    keyword = arm[ids.index(2)]
    for key, value in {'sm_detection_type': 'KEYWORD_DETECTION', 'module_lib': 'libcapiv2svacnnvendor.so',
                       'sample_rate': '16000', 'bit_width': '16', 'channel_count': '1'}.items():
        require(keyword[key] == value, 'wrong second-stage ' + key)
    profiles = capture_profiles(tree)
    for mode in unique_child(qc, 'operating_modes'):
        for name in mode.attrib.values():
            require(name in profiles, 'undefined QC capture profile ' + name)
    expected = {'capture_profile_handset': 'SINGLE_MIC_16KHZ_16BIT_RAW_LPI',
                'capture_profile_headset': 'SINGLE_MIC_16KHZ_16BIT_HEADSET_RAW_LPI'}
    require(unique_child(unique_child(qc, 'operating_modes'), 'low_power').attrib == expected,
            'unexpected QC low-power profile')
    for name in expected.values():
        profile = profiles[name]
        require(all(child.tag == 'param' for child in profile), 'unsupported QC capture profile structure')
        cp = params(profile)
        for key, value in {'sample_rate': '16000', 'channels': '1', 'bit_width': '16'}.items():
            require(cp.get(key) == value, 'wrong capture profile ' + name + ' ' + key)
    return {'uuid': QC_UUID, 'factory_type': 'PDK=100', 'parsed_module_type': 'PDK6=6',
            'pdk_param_ids': QC_FIRST, 'low_power_profiles': expected,
            'arm_keyword_library': keyword['module_lib'], 'output_pcm': '16000Hz mono PCM16'}
