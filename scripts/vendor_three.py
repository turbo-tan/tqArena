"""Fill static/vendor/three/ from the published npm package, file by file unchanged. Run it only to move to another version.

    uv run --no-sync python scripts/vendor_three.py [three-0.160.1.tgz]

Without a file the package is downloaded from registry.npmjs.org. Its SHA-512 must match the one below, which npm publishes
for this version. manifest.json then lists every file with its SHA-256; the server serves only files named there, and
tests/test_three_assets.py checks them. 0.160 is the last line that has both a classic build (window.THREE) and modules.
"""
import base64
import hashlib
import io
import json
from pathlib import Path
import posixpath
import re
import sys
import tarfile
import urllib.request

VERSION = "0.160.1"
SHA512 = "Bgl2wPJypDOZ1stAxwfWAcJ0WQf7QzlptsxkjYiURPz+n5k4RBDLsq+6f9Y75TYxn6aHLcWz+JNmwTOXWrQTBQ=="
TARGET = Path(__file__).resolve().parents[1] / "static" / "vendor" / "three"
JSM = "examples/jsm/"
FILES = ["LICENSE", "build/three.min.js", "build/three.module.min.js", "examples/fonts/LICENSE",
         "examples/fonts/helvetiker_regular.typeface.json", "examples/fonts/helvetiker_bold.typeface.json"]
# What a scene in a chat usually needs. Files that these import are added by themselves.
ADDONS = """
controls/ArcballControls controls/DragControls controls/FirstPersonControls controls/FlyControls controls/MapControls
controls/OrbitControls controls/PointerLockControls controls/TrackballControls controls/TransformControls
environments/RoomEnvironment geometries/ConvexGeometry geometries/DecalGeometry geometries/ParametricGeometries
geometries/ParametricGeometry geometries/RoundedBoxGeometry geometries/TeapotGeometry geometries/TextGeometry
helpers/VertexNormalsHelper libs/lil-gui.module.min libs/stats.module loaders/FontLoader loaders/GLTFLoader
loaders/OBJLoader loaders/RGBELoader loaders/STLLoader math/Capsule math/ConvexHull math/ImprovedNoise math/Lut
math/MeshSurfaceSampler math/Octree math/SimplexNoise objects/Lensflare objects/MarchingCubes objects/Reflector
objects/Sky objects/Water postprocessing/AfterimagePass postprocessing/BokehPass postprocessing/DotScreenPass
postprocessing/EffectComposer postprocessing/FilmPass postprocessing/GlitchPass postprocessing/OutlinePass
postprocessing/OutputPass postprocessing/RenderPass postprocessing/RenderPixelatedPass postprocessing/ShaderPass
postprocessing/SMAAPass postprocessing/UnrealBloomPass renderers/CSS2DRenderer renderers/CSS3DRenderer
shaders/BrightnessContrastShader shaders/ColorCorrectionShader shaders/FXAAShader shaders/GammaCorrectionShader
shaders/HueSaturationShader shaders/RGBShiftShader shaders/SepiaShader shaders/VignetteShader
utils/BufferGeometryUtils utils/SkeletonUtils
""".split()


def main():
    if len(sys.argv) > 1:
        data = Path(sys.argv[1]).read_bytes()
    else:
        with urllib.request.urlopen(f"https://registry.npmjs.org/three/-/three-{VERSION}.tgz", timeout=120) as response:
            data = response.read()
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != SHA512:
        sys.exit("The package does not have the expected SHA-512. Nothing was changed.")
    package = tarfile.open(fileobj=io.BytesIO(data))
    found = {}

    def add(name):
        if name in found:
            return
        found[name] = package.extractfile("package/" + name).read()
        if name.startswith(JSM):
            for other in re.findall(r"""(?:from|import)\s*['"](\.[^'"]+)['"]""", found[name].decode()):
                add(posixpath.normpath(posixpath.join(posixpath.dirname(name), other)))

    for name in FILES + [JSM + addon + ".js" for addon in ADDONS]:
        add(name)
    # Without the folder "build": .gitignore and the wheel leave folders with that name out.
    found = {name.removeprefix("build/"): content for name, content in found.items()}
    for name, content in found.items():
        path = TARGET / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    manifest = {"package": "three", "version": VERSION, "sha512": SHA512,
                "files": {name: hashlib.sha256(found[name]).hexdigest() for name in sorted(found)}}
    (TARGET / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    stale = [p for p in TARGET.rglob("*") if p.is_file() and p.relative_to(TARGET).as_posix() not in {*found, "manifest.json"}]
    print(f"{len(found)} files, {sum(map(len, found.values()))} bytes in {TARGET}")
    for path in stale:
        print("not in the list, delete it by hand:", path)


if __name__ == "__main__":
    main()
