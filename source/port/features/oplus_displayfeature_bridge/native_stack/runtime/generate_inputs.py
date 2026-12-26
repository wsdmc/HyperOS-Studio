"""Generate model tables from the explicitly selected current ColorOS input."""
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_json(path):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            require(key not in out, f"duplicate JSON key: {key}")
            out[key] = value
        return out
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def number(value, suffix="L"):
    require(not isinstance(value, bool), "boolean in numeric profile")
    try:
        parsed = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError("invalid profile number") from exc
    require(parsed.is_finite() and abs(parsed) < Decimal("1e30"), "invalid profile coefficient")
    return str(parsed) + suffix


def array(values):
    return "{" + ",".join(array(x) if isinstance(x, list) else number(x) for x in values) + "}"


def ordered(rows, field, count):
    result = sorted(rows, key=lambda row: row[field])
    require([row[field] for row in result] == list(range(count)), f"invalid {field} sequence")
    return result


def generate_profile(source, contract):
    data = read_json(source)
    for key, expected in contract["model_contract"].items():
        require(data.get(key) == expected, f"unsupported CWB model setting: {key}")
    common = data["CommonConfig"]
    require("IRRatioFormulaType" not in common, "unsupported IR formula")

    def coefficients(key, count):
        result = []
        for row in ordered(data[key], "channel", 4):
            levels = ordered(row["Parameter"], "level", 9)
            if key == "LinearityCompensation":
                require(all(level["type"] == 3 for level in levels), "unsupported linearity model")
            result.append([[level["Parameter" + str(i)] for i in range(count)] for level in levels])
        return result

    ranges = ordered(data["LinearityBrightnessRange"], "Level", 9)
    require(ranges[0]["BrightnessMin"] == 1 and ranges[-1]["BrightnessMax"] == 4094,
            "unsupported brightness range")
    require(all(b["BrightnessMin"] == a["BrightnessMax"] + 1 for a, b in zip(ranges, ranges[1:])),
            "noncontiguous brightness ranges")
    text = "// Generated from the current ColorOS model; individual calibration is read live.\n"
    text += "static constexpr int kBrightnessMax[9]={" + ",".join(str(x["BrightnessMax"]) for x in ranges) + "};\n"
    for key, name, count in (("LinearityCompensation", "kLinearity", 4),
                             ("LightLeakageCalculation", "kLeak", 35),
                             ("LightLeakageRatio", "kRatio", 20)):
        text += f"static constexpr long double {name}[4][9][{count}]=" + array(coefficients(key, count)) + ";\n"
    golden = ordered(data["LightLeakageGolden"], "level", 9)
    require(all(Decimal(number(row[x + "Golden"], "")) > 0 for row in golden for x in "RGBC"), "invalid model golden")
    text += "static constexpr long double kGolden[9][4]=" + array([[r[x + "Golden"] for x in "RGBC"] for r in golden]) + ";\n"
    lux, count = [], []
    for ir, lower in (("LIR", "Lir"), ("HIR", "Hir"), ("SuperHIR", "SuperHir")):
        rows = ordered(data["LuxCoeff" + ir + "_V2_1"], "Level", 3)
        lux.append([[r["Channel" + x] for x in "RGBC"] for r in rows])
        rows = ordered(data["LuxCoeff" + lower + "ChCountPolicy"], "Level", 1)
        count.append([rows[0]["Channel" + x] for x in "RGBC"])
    text += "static constexpr long double kLux[3][3][4]=" + array(lux) + ";\n"
    text += "static constexpr long double kCountLux[3][4]=" + array(count) + ";\n"
    off = [[[r["Channel" + x] for x in "RGBC"]
            for r in ordered(data["LuxCoeff" + ir + "ScreenOff"], "Level", 2)]
           for ir in ("Lir", "Hir", "SuperHir")]
    cct = []
    for ir in ("LIR", "HIR"):
        rows = sorted(data["CCTCoeff" + ir + "_V2_1"], key=lambda r: (r["Level"], r["Component"]))
        require([(r["Level"], r["Component"]) for r in rows] == [(i, j) for i in range(3) for j in range(3)],
                "invalid CCT coefficient sequence")
        cct.append([[[r["Channel" + x] for x in "RGBC"] for r in rows[i:i + 3]] for i in range(0, 9, 3)])
    windows = []
    for row, group in zip(ordered(data["CCTSegmentRange"], "Level", 5),
                          ordered(data["CCTSegmentPureColorParameter"], "Level", 5)):
        colors = ordered(group["CCTPureColorParameter"], "PureColorId", 10)
        gray, low, special = colors[0], colors[8], colors[9]
        require(all(colors[i]["LeakRatioMin"] == colors[i]["LeakRatioMax"] == 0 for i in range(1, 7)),
                "unsupported CCT color window")
        require(all(colors[7][k] == gray[k] for k in ("GreyScaleDeltaThreshold", "LeakRatioMin", "LeakRatioMax")),
                "unsupported CCT gray window")
        values = [row[k] for k in ("LuxMin", "LuxMax", "CCTMaxLeakRatioThreshold", "CCTLeakRatioThreshold")]
        values += [gray[k] for k in ("GreyScaleDeltaThreshold", "LeakRatioMin", "LeakRatioMax")]
        values += [low[k] for k in ("ColorScaleMax", "GreyScaleDeltaThreshold", "ColorScaleRatioMin", "LeakRatioMin", "LeakRatioMax")]
        values += [special[k] for k in ("RED_ColorScaleMin", "RED_ColorScaleMax", "GREEN_ColorScaleMin", "GREEN_ColorScaleMax",
                                      "BLUE_ColorScaleMin", "BLUE_ColorScaleMax", "LeakRatioMin", "LeakRatioMax")]
        windows.append("{" + ",".join(number(v, "") for v in values) + "}")
    window_type = ("struct CctWindow {int low,high;double ratio,leak,gray_delta,gray_low,gray_high;\n"
                   "double low_r,low_g,low_b,low_min,low_max;\n"
                   "double special_rlo,special_rhi,special_glo,special_ghi,special_blo,special_bhi,special_min,special_max;};\n")
    return {"profile.inc": text,
            "screenoff_profile.inc": "static constexpr long double kOffLux[3][2][4]=" + array(off) + ";\n",
            "cct_profile.inc": "static constexpr long double kCctCoeff[2][3][3][4]=" + array(cct) + ";\n",
            "cct_windows.inc": window_type + "static constexpr CctWindow kCctWindows[]={\n" + ",\n".join(windows) + "\n};\n"}


LUT_INPUTS = (("vivid", "Game_Vivid_Fliter.txt", 406),
              ("cinema", "Game_HighDynamicRange_Fliter.txt", 404),
              ("old_movie", "Game_OldMovie_Fliter.txt", 407))


def generate_luts(folder):
    result = []
    for name, filename, index in LUT_INPUTS:
        rows = [list(map(int, line.split())) for line in (folder / filename).read_text(encoding="utf-8").splitlines() if line.strip()]
        require(len(rows) == 4913 and all(len(row) == 6 and all(0 <= v <= 4095 for v in row) for row in rows),
                f"unsupported factory LUT: {filename}")
        axes = [sorted({row[i] for row in rows}) for i in range(3)]
        require(all(len(axis) == 17 for axis in axes), f"invalid LUT grid: {filename}")
        require(all(row[:3] == [axes[0][i % 17], axes[1][i // 17 % 17], axes[2][i // 289]] for i, row in enumerate(rows)),
                f"invalid LUT ordering: {filename}")
        # Original OldMovie uses a distinct input coordinate convention. The
        # tested consumer indexes these factory tables directly; only the
        # preceding panel calibration LUT is interpolated on a uniform grid.
        result.append("static const Lut " + name + "={0," + str(index) + ",1,4913,{")
        result += ["{{" + ",".join(map(str, row[:3])) + "},{" + ",".join(map(str, row[3:])) + "}}," for row in rows]
        result.append("}};")
    return "\n".join(result) + "\n"
