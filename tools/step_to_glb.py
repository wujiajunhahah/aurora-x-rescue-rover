"""STEP -> 按部件分组的 GLB。用法: step_to_glb.py <in.step> <out.glb> [linear_deflection_mm]

读取装配结构与颜色，逐个叶子零件三角化，按顶层部件分组，
对每个零件单独简化（保留颜色），最后导出带层级和名称的 GLB。
"""

import sys
import time

import fast_simplification
import numpy as np
import trimesh
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_Color
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.collections import Sequence_TDF_Label
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

src, out = sys.argv[1], sys.argv[2]
defl = float(sys.argv[3]) if len(sys.argv) > 3 else 0.4
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:6.0f}s]", *a, flush=True)


app = XCAFApp_Application.GetApplication_s()
doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)
reader = STEPCAFControl_Reader()
reader.SetColorMode(True)
reader.SetNameMode(True)
log("reading", src)
if reader.ReadFile(src) != IFSelect_RetDone:
    sys.exit("ReadFile failed")
log("transferring")
reader.Transfer(doc)
log("transferred")

shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())


def label_name(label):
    attr = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return attr.Get().ToExtString()
    return ""


def label_color(label):
    c = Quantity_Color()
    for ct in (XCAFDoc_ColorType.XCAFDoc_ColorSurf, XCAFDoc_ColorType.XCAFDoc_ColorGen):
        if color_tool.GetColor_s(label, ct, c):
            return (c.Red(), c.Green(), c.Blue())
    return None


leaves = []  # (group_name, leaf_name, shape, color)


def walk(label, loc, group, depth):
    name = label_name(label)
    if depth == 1:
        group = name or f"part{len(leaves)}"
    if shape_tool.IsAssembly_s(label):
        comps = Sequence_TDF_Label()
        shape_tool.GetComponents_s(label, comps)
        for i in range(1, comps.Length() + 1):
            comp = comps.Value(i)
            ref = TDF_Label()
            if shape_tool.GetReferredShape_s(comp, ref):
                cloc = shape_tool.GetLocation_s(comp)
                walk(ref, loc.Multiplied(cloc), group, depth + 1)
    else:
        base = shape_tool.GetShape_s(label)
        leaves.append((group or name, name, base.Moved(loc), label_color(label), base))


top = Sequence_TDF_Label()
shape_tool.GetFreeShapes(top)
for i in range(1, top.Length() + 1):
    walk(top.Value(i), TopLoc_Location(), "", 0)
log("leaf parts:", len(leaves))


def face_color(face):
    c = Quantity_Color()
    for ct in (XCAFDoc_ColorType.XCAFDoc_ColorSurf, XCAFDoc_ColorType.XCAFDoc_ColorGen):
        if color_tool.GetColor(face, ct, c):
            return (round(c.Red(), 4), round(c.Green(), 4), round(c.Blue(), 4))
    return None


def triangulate(shape, base):
    """按面颜色分桶：返回 {颜色: (顶点数组, 三角形数组)}，颜色为 None 表示该面没有颜色。"""
    BRepMesh_IncrementalMesh(shape, defl, False, 0.4, True)
    buckets = {}
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    bexp = TopExp_Explorer(base, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face(exp.Current())
        bface = TopoDS.Face(bexp.Current()) if bexp.More() else None
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None:
            b = buckets.setdefault(
                face_color(bface) if bface is not None else None, {"pts": [], "tris": [], "n": 0}
            )
            trsf = loc.Transformation()
            n = tri.NbNodes()
            for k in range(1, n + 1):
                p = tri.Node(k).Transformed(trsf)
                b["pts"].append((p.X(), p.Y(), p.Z()))
            rev = face.Orientation() == TopAbs_REVERSED
            for k in range(1, tri.NbTriangles() + 1):
                a, bb, c = tri.Triangle(k).Get()
                a, bb, c = a - 1 + b["n"], bb - 1 + b["n"], c - 1 + b["n"]
                b["tris"].append((a, c, bb) if rev else (a, bb, c))
            b["n"] += n
        exp.Next()
        if bexp.More():
            bexp.Next()
    return {
        c: (np.array(b["pts"], dtype=np.float64), np.array(b["tris"], dtype=np.int64))
        for c, b in buckets.items()
        if b["tris"]
    }


scene = trimesh.Scene()
group_ids = {}
group_info = {}
total_raw = total_out = 0
for idx, (group, name, shape, label_rgb, base) in enumerate(leaves):
    gid = group_ids.setdefault(group, f"G{len(group_ids):02d}")
    gi = group_info.setdefault(
        gid, {"raw_name": group, "parts": 0, "tris": 0, "lo": None, "hi": None}
    )
    gi["parts"] += 1
    for k, (face_rgb, (v, f)) in enumerate(triangulate(shape, base).items()):
        total_raw += len(f)
        if len(f) > 6000:
            keep = max(0.55, 6000 / len(f))
            v2, f2 = fast_simplification.simplify(
                v.astype(np.float32), f.astype(np.int32), target_reduction=1 - keep
            )
            if len(f2) > 0:
                v, f = v2.astype(np.float64), f2.astype(np.int64)
        total_out += len(f)
        m = trimesh.Trimesh(vertices=v * 0.001, faces=f, process=False)  # mm -> m
        rgb = face_rgb or label_rgb or (0.55, 0.55, 0.58)
        m.visual = trimesh.visual.TextureVisuals(
            material=trimesh.visual.material.PBRMaterial(
                baseColorFactor=[rgb[0], rgb[1], rgb[2], 1.0],
                metallicFactor=0.1,
                roughnessFactor=0.7,
            )
        )
        gi["tris"] += int(len(f))
        lo, hi = (v * 0.001).min(axis=0), (v * 0.001).max(axis=0)
        gi["lo"] = lo if gi["lo"] is None else np.minimum(gi["lo"], lo)
        gi["hi"] = hi if gi["hi"] is None else np.maximum(gi["hi"], hi)
        scene.add_geometry(m, node_name=f"{gid}|{idx}.{k}", geom_name=f"g{idx}_{k}")
    if idx % 50 == 0:
        log(f"{idx}/{len(leaves)} raw={total_raw} out={total_out}")

log(f"triangles raw={total_raw} kept={total_out}; exporting")
scene.export(out)
import json

json.dump(
    {
        k: {
            "raw_name": v["raw_name"],
            "parts": v["parts"],
            "tris": v["tris"],
            "lo": v["lo"].tolist(),
            "hi": v["hi"].tolist(),
        }
        for k, v in group_info.items()
    },
    open(out.replace(".glb", ".groups.json"), "w"),
    ensure_ascii=False,
)
log("done", out)
