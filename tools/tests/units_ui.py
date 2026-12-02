# Discord (ReVerthex): millimetres set in Blender mode stay after going back to Blenda mode.
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
res = []
def ok(n, c):
    res.append(c); print("UNITS", "ok  " if c else "FAIL", n, flush=True)
u = lambda: bpy.context.scene.unit_settings.length_unit
def s1(): ok("Blenda mode starts in centimetres (%s)" % u(), u() == "CENTIMETERS")
def s2():
    from blenda4d import switch; switch.set_mode(False)
def s3(): bpy.context.scene.unit_settings.length_unit = "MILLIMETERS"
def s4():
    from blenda4d import switch; switch.set_mode(True)
def s5():
    ok("millimetres kept after Blender mode and back (%s)" % u(), u() == "MILLIMETERS")
    print("UNITS", "PASS" if all(res) else "FAILED", flush=True)
N = lambda k: [lambda: None] * k
ui.PLAN += [s1, *N(1), s2, *N(2), s3, *N(1), s4, *N(2), s5, done, lambda: bpy.ops.wm.quit_blender()]
