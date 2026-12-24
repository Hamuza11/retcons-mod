"""Strict reader for Source studio model headers (.mdl).

Layouts follow Valve's studio.h for MDL versions 44 to 49. The reader validates the magic,
version, record counts, table bounds and every string offset before it returns an MdlFile.
"""

from dataclasses import dataclass

from .errors import SourceFormatError, cstr, f32s, i32, need, rel_cstr

SUPPORTED_MDL_VERSIONS = tuple(range(44, 50))
MAX_BONES = 4096
MAX_TEXTURES = 8192
MAX_CD_TEXTURES = 256
MAX_SKIN_REFS = 4096
MAX_SKIN_FAMILIES = 256
MAX_BODY_PARTS = 1024
MAX_MODELS = 256
MAX_MESHES = 65535
MAX_EYES = 32
BONE_SIZE = 216
BODY_PART_SIZE = 16
MODEL_SIZE = 148
MESH_SIZE = 116
EYE_SIZE = 172
VERTEX_RECORD_BYTES = 48

# The fields used by the converter have the same offsets in MDL v44 through v49. Keeping a
# version-keyed table makes a new version an explicit choice instead of an accidental parse.
def _layout(version):
    return {
        "min_size": 312,
        "checksum": 8,
        "name": 12,
        "flags": 152,
        "numbones": 156,
        "boneindex": 160,
        "numtextures": 204,
        "textureindex": 208,
        "numcdtextures": 212,
        "cdtextureindex": 216,
        "numskinref": 220,
        "numskinfamilies": 224,
        "skinindex": 228,
        "numbodyparts": 232,
        "bodypartindex": 236,
        "surfaceprop": 308,
    }


MDL_LAYOUTS = {v: _layout(v) for v in SUPPORTED_MDL_VERSIONS}


@dataclass(frozen=True)
class MdlBone:
    name: str
    parent: int
    pos: tuple
    quat: tuple
    rot: tuple
    posscale: tuple
    rotscale: tuple
    pose_to_bone: tuple


@dataclass(frozen=True)
class MdlMesh:
    index: int
    material: int
    num_vertices: int
    vertex_offset: int
    num_flexes: int
    flex_index: int
    material_type: int
    material_param: int
    mesh_id: int
    offset: int


@dataclass(frozen=True)
class MdlEye:
    bone: int
    origin: tuple
    up: tuple
    forward: tuple
    iris_scale: float


@dataclass(frozen=True)
class MdlModel:
    index: int
    name: str
    num_meshes: int
    mesh_offset: int
    num_vertices: int
    vertex_index: int
    meshes: tuple
    eyes: tuple
    offset: int

    @property
    def vertex_base(self):
        return self.vertex_index // VERTEX_RECORD_BYTES


@dataclass(frozen=True)
class MdlBodyPart:
    index: int
    name: str
    num_models: int
    model_offset: int
    models: tuple
    offset: int


@dataclass(frozen=True)
class MdlFile:
    path: str
    version: int
    checksum: int
    name: str
    flags: int
    bones: tuple
    textures: tuple
    cdmaterials: tuple
    skin_refs: tuple
    bodyparts: tuple
    surfaceprop: str = None

    def texture_name(self, mesh, skin=0):
        """Texture name for a mesh, after the skin family table."""
        material = mesh.material
        if self.skin_refs and self.skin_refs[0]:
            family = skin if 0 <= skin < len(self.skin_refs) else 0
            refs = self.skin_refs[family]
            index = refs[material] if 0 <= material < len(refs) else material
        else:
            index = material
        return self.textures[index] if 0 <= index < len(self.textures) else ""

    def meshes(self):
        """Yields (bodypart index, model index, mesh) for every sub-model in file order."""
        for bp in self.bodyparts:
            for model in bp.models:
                for mesh in model.meshes:
                    yield bp.index, model.index, mesh


def _parse_bones(data, offset, count, path):
    if count < 0 or count > MAX_BONES:
        raise SourceFormatError(f"{path}: bone count {count} is out of range")
    if count:
        need(data, offset, count * BONE_SIZE, path, "bone table")
    bones = []
    for i in range(count):
        o = offset + i * BONE_SIZE
        name = rel_cstr(data, o, i32(data, o, path, "bone name offset"), path, "bone name")
        parent = i32(data, o + 4, path, "bone parent")
        if parent < -1 or parent >= i:
            raise SourceFormatError(f"{path}: bone {i} has invalid parent {parent}")
        pos = f32s(data, o + 32, 3, path, "bone position")
        quat = f32s(data, o + 44, 4, path, "bone rotation")
        rot = f32s(data, o + 60, 3, path, "bone euler rotation")
        posscale = f32s(data, o + 72, 3, path, "bone position scale")
        rotscale = f32s(data, o + 84, 3, path, "bone rotation scale")
        m = f32s(data, o + 96, 12, path, "bone pose-to-bone matrix")
        bones.append(MdlBone(name.lower(), parent, pos, quat, rot, posscale, rotscale,
                             (m[0:4], m[4:8], m[8:12])))
    return tuple(bones)


def _parse_eyes(data, model_offset, num_eyes, eye_offset, num_bones, path, label):
    if num_eyes < 0 or num_eyes > MAX_EYES:
        raise SourceFormatError(f"{path}: {label} has invalid eye count {num_eyes}")
    if not num_eyes:
        return ()
    need(data, model_offset + eye_offset, num_eyes * EYE_SIZE, path, f"{label} eye table")
    eyes = []
    for i in range(num_eyes):
        o = model_offset + eye_offset + i * EYE_SIZE
        bone = i32(data, o + 4, path, "eye bone")
        if bone < 0 or (num_bones and bone >= num_bones) or (not num_bones and bone != 0):
            raise SourceFormatError(f"{path}: {label} eye {i} has invalid bone {bone}")
        origin = f32s(data, o + 8, 3, path, "eye origin")
        up = f32s(data, o + 28, 3, path, "eye up")
        forward = f32s(data, o + 40, 3, path, "eye forward")
        iris = f32s(data, o + 60, 1, path, "eye iris scale")[0]
        if not 0.0 < iris < 100.0:
            raise SourceFormatError(f"{path}: {label} eye {i} has invalid iris scale {iris}")
        eyes.append(MdlEye(bone, origin, up, forward, iris))
    return tuple(eyes)


def _parse_meshes(data, model_offset, num_meshes, mesh_offset, num_vertices, num_eyes, path,
                  label, num_textures, num_skinref):
    if num_meshes < 0 or num_meshes > MAX_MESHES:
        raise SourceFormatError(f"{path}: {label} has invalid mesh count {num_meshes}")
    if not num_meshes:
        return ()
    need(data, model_offset + mesh_offset, num_meshes * MESH_SIZE, path, f"{label} mesh table")
    meshes = []
    for i in range(num_meshes):
        o = model_offset + mesh_offset + i * MESH_SIZE
        material = i32(data, o, path, "mesh material")
        if num_skinref:
            if not 0 <= material < num_skinref:
                raise SourceFormatError(f"{path}: {label} mesh {i} material {material} is outside the {num_skinref} skin references")
        elif num_textures:
            if not 0 <= material < num_textures:
                raise SourceFormatError(f"{path}: {label} mesh {i} material {material} is outside the {num_textures} textures")
        elif material != 0:
            raise SourceFormatError(f"{path}: {label} mesh {i} material {material} has no texture table")
        num_vertices_mesh = i32(data, o + 8, path, "mesh vertex count")
        vertex_offset = i32(data, o + 12, path, "mesh vertex offset")
        num_flexes = i32(data, o + 16, path, "mesh flex count")
        flex_index = i32(data, o + 20, path, "mesh flex index")
        mat_type = i32(data, o + 24, path, "mesh material type")
        mat_param = i32(data, o + 28, path, "mesh material parameter")
        mesh_id = i32(data, o + 32, path, "mesh id")
        if num_vertices_mesh < 0 or vertex_offset < 0:
            raise SourceFormatError(f"{path}: {label} mesh {i} has a negative vertex count or offset")
        if vertex_offset + num_vertices_mesh > num_vertices:
            raise SourceFormatError(f"{path}: {label} mesh {i} vertex range exceeds the model vertex count")
        if num_flexes < 0 or flex_index < 0:
            raise SourceFormatError(f"{path}: {label} mesh {i} has a negative flex count or offset")
        if num_flexes:
            need(data, o + flex_index, num_flexes * 60, path, f"{label} mesh {i} flex table")
        if mat_type == 1 and not 0 <= mat_param < num_eyes:
            raise SourceFormatError(f"{path}: {label} mesh {i} eye material parameter {mat_param} is out of range")
        meshes.append(MdlMesh(i, material, num_vertices_mesh, vertex_offset, num_flexes, flex_index,
                              mat_type, mat_param, mesh_id, o))
    return tuple(meshes)


def _parse_bodyparts(data, offset, count, textures_count, skin_refs, path, num_bones=0):
    if count < 0 or count > MAX_BODY_PARTS:
        raise SourceFormatError(f"{path}: body part count {count} is out of range")
    if count:
        need(data, offset, count * BODY_PART_SIZE, path, "body part table")
    num_skinref = len(skin_refs[0]) if skin_refs else 0
    parts = []
    for bpi in range(count):
        o = offset + bpi * BODY_PART_SIZE
        name = rel_cstr(data, o, i32(data, o, path, "body part name offset"), path, "body part name")
        num_models = i32(data, o + 4, path, "body part model count")
        model_offset = i32(data, o + 12, path, "body part model offset")
        if num_models < 0 or num_models > MAX_MODELS:
            raise SourceFormatError(f"{path}: body part {bpi} has invalid model count {num_models}")
        if model_offset < 0:
            raise SourceFormatError(f"{path}: body part {bpi} has a negative model offset")
        base = o + model_offset
        if num_models:
            need(data, base, num_models * MODEL_SIZE, path, f"body part {bpi} model table")
        models = []
        for mi in range(num_models):
            mo = base + mi * MODEL_SIZE
            label = f"body part {bpi} model {mi}"
            model_name = cstr(data, mo, path, f"{label} name", limit=64)
            num_meshes = i32(data, mo + 72, path, f"{label} mesh count")
            mesh_offset = i32(data, mo + 76, path, f"{label} mesh offset")
            num_vertices = i32(data, mo + 80, path, f"{label} vertex count")
            vertex_index = i32(data, mo + 84, path, f"{label} vertex index")
            num_eyes = i32(data, mo + 100, path, f"{label} eye count")
            eye_offset = i32(data, mo + 104, path, f"{label} eye offset")
            if vertex_index < 0 or vertex_index % VERTEX_RECORD_BYTES:
                raise SourceFormatError(f"{path}: {label} vertex index {vertex_index} is not a 48-byte vertex offset")
            if num_vertices < 0 or num_meshes < 0 or mesh_offset < 0 or eye_offset < 0:
                raise SourceFormatError(f"{path}: {label} has a negative count or offset")
            eyes = _parse_eyes(data, mo, num_eyes, eye_offset, num_bones, path, label)
            meshes = _parse_meshes(data, mo, num_meshes, mesh_offset, num_vertices, num_eyes, path,
                                   label, textures_count, num_skinref)
            models.append(MdlModel(mi, model_name, num_meshes, mesh_offset, num_vertices,
                                   vertex_index, meshes, eyes, mo))
        parts.append(MdlBodyPart(bpi, name, num_models, model_offset, tuple(models), o))
    return tuple(parts)


def read_mdl(data, path="<mdl>"):
    """Parses an MDL buffer or raises SourceFormatError with the exact broken field."""
    if data is None:
        raise SourceFormatError(f"{path}: missing MDL data")
    if len(data) < 4 or bytes(data[:4]) != b"IDST":
        raise SourceFormatError(f"{path}: not a studio model (missing IDST magic)")
    if len(data) < 8:
        raise SourceFormatError(f"{path}: truncated studio header")
    version = i32(data, 4, path, "version")
    layout = MDL_LAYOUTS.get(version)
    if layout is None:
        raise SourceFormatError(f"{path}: unsupported MDL version {version} (supported: 44 to 49)")
    need(data, 0, layout["min_size"], path, "studio header")

    checksum = i32(data, layout["checksum"], path, "checksum")
    name = cstr(data, layout["name"], path, "model name", limit=64)
    flags = i32(data, layout["flags"], path, "flags")
    num_bones = i32(data, layout["numbones"], path, "bone count")
    bone_index = i32(data, layout["boneindex"], path, "bone index")
    num_textures = i32(data, layout["numtextures"], path, "texture count")
    texture_index = i32(data, layout["textureindex"], path, "texture index")
    num_cd = i32(data, layout["numcdtextures"], path, "CD material count")
    cd_index = i32(data, layout["cdtextureindex"], path, "CD material index")
    num_skinref = i32(data, layout["numskinref"], path, "skin reference count")
    num_skinfam = i32(data, layout["numskinfamilies"], path, "skin family count")
    skin_index = i32(data, layout["skinindex"], path, "skin index")
    num_bp = i32(data, layout["numbodyparts"], path, "body part count")
    bp_index = i32(data, layout["bodypartindex"], path, "body part index")
    surfaceprop_index = i32(data, layout["surfaceprop"], path, "surface property index")

    if num_bones < 0 or num_bones > MAX_BONES:
        raise SourceFormatError(f"{path}: bone count {num_bones} is out of range")
    if num_textures < 0 or num_textures > MAX_TEXTURES:
        raise SourceFormatError(f"{path}: texture count {num_textures} is out of range")
    if num_cd < 0 or num_cd > MAX_CD_TEXTURES:
        raise SourceFormatError(f"{path}: CD material count {num_cd} is out of range")
    if num_skinref < 0 or num_skinref > MAX_SKIN_REFS:
        raise SourceFormatError(f"{path}: skin reference count {num_skinref} is out of range")
    if num_skinfam < 0 or num_skinfam > MAX_SKIN_FAMILIES:
        raise SourceFormatError(f"{path}: skin family count {num_skinfam} is out of range")
    if bone_index < 0:
        raise SourceFormatError(f"{path}: bone index offset {bone_index} is negative")
    if texture_index < 0:
        raise SourceFormatError(f"{path}: texture index offset {texture_index} is negative")
    if cd_index < 0:
        raise SourceFormatError(f"{path}: CD material index offset {cd_index} is negative")
    if skin_index < 0:
        raise SourceFormatError(f"{path}: skin index offset {skin_index} is negative")
    if num_textures:
        need(data, texture_index, num_textures * 64, path, "texture table")
    if num_cd:
        need(data, cd_index, num_cd * 4, path, "CD material table")

    bones = _parse_bones(data, bone_index, num_bones, path)
    textures = []
    for i in range(num_textures):
        o = texture_index + i * 64
        textures.append(rel_cstr(data, o, i32(data, o, path, "texture name offset"), path, "texture name"))
    cdmaterials = []
    for i in range(num_cd):
        ofs = i32(data, cd_index + i * 4, path, "CD material string offset")
        if ofs < 0:
            raise SourceFormatError(f"{path}: CD material {i} has a negative string offset")
        cdmaterials.append(cstr(data, ofs, path, "CD material string"))

    skin_refs = []
    if num_skinfam and num_skinref:
        need(data, skin_index, num_skinfam * num_skinref * 2, path, "skin table")
        for family in range(num_skinfam):
            refs = []
            for ref in range(num_skinref):
                o = skin_index + (family * num_skinref + ref) * 2
                value = int.from_bytes(data[o:o + 2], "little", signed=True)
                if not -1 <= value < max(1, num_textures):
                    raise SourceFormatError(f"{path}: skin family {family} reference {ref} has invalid texture index {value}")
                refs.append(value)
            skin_refs.append(tuple(refs))
    elif num_skinfam and not num_skinref:
        raise SourceFormatError(f"{path}: skin families exist with no skin references")

    bodyparts = _parse_bodyparts(data, bp_index, num_bp, num_textures, skin_refs, path, num_bones)
    surfaceprop = None
    if surfaceprop_index:
        if surfaceprop_index < 0 or surfaceprop_index >= len(data):
            raise SourceFormatError(f"{path}: surface property string offset {surfaceprop_index} is out of range")
        surfaceprop = cstr(data, surfaceprop_index, path, "surface property")

    return MdlFile(path, version, checksum, name, flags, bones, tuple(textures), tuple(cdmaterials),
                   tuple(skin_refs), bodyparts, surfaceprop)
