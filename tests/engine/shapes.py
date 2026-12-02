from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt


def plate():
	return BRepPrimAPI_MakeBox(100.0, 80.0, 2.0).Shape()


def box(corner: tuple[float, float, float], size: tuple[float, float, float]):
	return BRepPrimAPI_MakeBox(gp_Pnt(*corner), *size).Shape()


def cylinder(origin: tuple[float, float, float], direction: tuple[float, float, float], radius, height):
	return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*origin), gp_Dir(*direction)), radius, height).Shape()


def l_bracket():
	"""L-bracket, t=1.6, inner bend radius 2, bend axis along Y through (0, y, 3.6), legs 40 mm past the bend, 30 mm wide."""
	ring = BRepAlgoAPI_Cut(
		cylinder((0, 0, 3.6), (0, 1, 0), 3.6, 30), cylinder((0, 0, 3.6), (0, 1, 0), 2.0, 30)
	)
	bend = BRepAlgoAPI_Common(ring.Shape(), box((0, 0, 0), (3.6, 30, 3.6))).Shape()
	base = BRepAlgoAPI_Fuse(box((-40, 0, 0), (40, 30, 1.6)), bend).Shape()
	return BRepAlgoAPI_Fuse(base, box((2.0, 0, 3.6), (1.6, 30, 40))).Shape()
