import json
import unittest

from robot_mcp import SafetyError, TaskError, World
from robot_mcp.schema import validate
from robot_mcp.world import Rect


class Geometry(unittest.TestCase):
    def test_rect_contains(self):
        r = Rect(0.0, 0.0, 2.0, 1.0)
        self.assertTrue(r.contains(1.0, 0.5))
        self.assertTrue(r.contains(0.0, 1.0))           # the edge counts
        self.assertFalse(r.contains(2.1, 0.5))
        self.assertEqual(r.center, (1.0, 0.5))

    def test_segment_crossing(self):
        r = Rect(1.0, 1.0, 2.0, 2.0)
        self.assertTrue(r.crossed_by(0.0, 1.5, 3.0, 1.5))       # straight through
        self.assertTrue(r.crossed_by(1.5, 1.5, 1.6, 1.6))       # entirely inside
        self.assertTrue(r.crossed_by(0.0, 0.0, 1.0, 1.0))       # ends on the corner
        self.assertTrue(r.crossed_by(0.0, 2.0, 3.0, 2.0))       # runs along the edge
        self.assertFalse(r.crossed_by(0.0, 0.0, 3.0, 0.5))      # passes below
        self.assertFalse(r.crossed_by(0.0, 0.0, 0.9, 0.9))      # stops short
        self.assertFalse(r.crossed_by(2.5, 0.0, 2.5, 3.0))      # passes beside
        self.assertFalse(r.crossed_by(3.0, 3.0, 3.0, 3.0))      # a point outside
        self.assertTrue(r.crossed_by(1.5, 1.5, 1.5, 1.5))       # a point inside


class Scene(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_state_is_json_and_complete(self):
        state = json.loads(json.dumps(self.world.state()))
        self.assertEqual({o["id"] for o in state["objects"]}, {"red_1", "red_2", "blue_1", "blue_2", "green_1"})
        self.assertEqual({b["name"] for b in state["bins"]}, {"red_bin", "blue_bin"})
        self.assertEqual(state["keep_out_zones"][0]["name"], "operator_zone")
        self.assertEqual(state["gripper"], {"x": 0.1, "y": 0.05, "holding": None})
        self.assertFalse(state["emergency_stop"]["engaged"])
        self.assertTrue(all(o["status"] == "on_table" and o["clear_on_top"] for o in state["objects"]))

    def test_initial_scene_is_consistent(self):
        w = self.world
        blocks = list(w.blocks.values())
        for i, a in enumerate(blocks):
            self.assertTrue(w.workspace.contains(a.x, a.y))
            self.assertFalse(any(z.contains(a.x, a.y) for z in w.keep_out.values()))
            self.assertFalse(any(b.rect.contains(a.x, a.y) for b in w.bins.values()))
            for b in blocks[i + 1:]:
                self.assertGreaterEqual(((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5, 0.06)
        for bin_ in w.bins.values():
            cx, cy = bin_.rect.center
            self.assertTrue(w.workspace.contains(cx, cy))
            self.assertFalse(any(z.contains(cx, cy) for z in w.keep_out.values()))


class Skills(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def test_pick_and_place(self):
        w = self.world
        w.pick("red_1")
        self.assertEqual(w.holding, "red_1")
        self.assertEqual(w.gripper, (0.20, 0.15))
        self.assertTrue(w.blocks["red_1"].held)
        w.place(0.40, 0.10)
        self.assertIsNone(w.holding)
        self.assertEqual((w.blocks["red_1"].x, w.blocks["red_1"].y), (0.40, 0.10))
        self.assertFalse(w.blocks["red_1"].held)
        self.assertEqual(w.moves, 2)
        self.assertAlmostEqual(w.distance, (0.1 ** 2 + 0.1 ** 2) ** 0.5 + (0.2 ** 2 + 0.05 ** 2) ** 0.5)

    def test_held_block_travels_with_the_gripper(self):
        w = self.world
        w.pick("red_1")
        w.move_to(0.30, 0.05)
        self.assertEqual((w.blocks["red_1"].x, w.blocks["red_1"].y), (0.30, 0.05))
        self.assertEqual(w.state()["objects"][0]["status"], "held")

    def test_task_errors_change_nothing(self):
        w = self.world
        before = json.dumps(w.state())
        with self.assertRaises(TaskError):
            w.pick("purple_9")
        with self.assertRaises(TaskError):
            w.place(0.4, 0.1)                   # holding nothing
        with self.assertRaises(TaskError):
            w.place_in_bin("red_bin")
        with self.assertRaises(TaskError):
            w.stack_on("red_1")
        self.assertEqual(json.dumps(w.state()), before)
        w.pick("red_1")
        held = json.dumps(w.state())
        with self.assertRaises(TaskError):
            w.pick("blue_2")                    # hands full
        with self.assertRaises(TaskError):
            w.place_in_bin("green_bin")         # no such bin
        with self.assertRaises(TaskError):
            w.stack_on("red_1")                 # on itself
        with self.assertRaises(TaskError):
            w.place(0.45, 0.22)                 # 2 cm from blue_2
        with self.assertRaises(TaskError):
            w.place(0.86, 0.13)                 # inside red_bin: use place_in_bin
        self.assertEqual(json.dumps(w.state()), held)

    def test_stacking(self):
        w = self.world
        w.pick("red_1")
        w.stack_on("green_1")
        self.assertEqual(w.blocks["red_1"].on, "green_1")
        self.assertEqual((w.blocks["red_1"].x, w.blocks["red_1"].y), (0.15, 0.30))
        with self.assertRaises(TaskError):
            w.pick("green_1")                   # something is on top of it
        w.pick("blue_1")
        with self.assertRaises(TaskError):
            w.stack_on("green_1")               # must go on the top block
        w.stack_on("red_1")                     # three high: allowed
        w.pick("blue_2")
        with self.assertRaises(SafetyError):
            w.stack_on("blue_1")                # four high: refused
        self.assertEqual(w.holding, "blue_2")
        # Taking the top block off frees the one below.
        w.place(0.40, 0.10)
        w.pick("blue_1")
        self.assertIsNone(w.blocks["blue_1"].on)
        w.place(0.30, 0.10)
        w.pick("red_1")
        self.assertEqual(w.holding, "red_1")

    def test_bins_fill_up(self):
        w = self.world
        w.bins["red_bin"].capacity = 1
        w.pick("red_1")
        w.place_in_bin("red_bin")
        self.assertEqual(w.bins["red_bin"].contents, ["red_1"])
        self.assertEqual(w.blocks["red_1"].in_bin, "red_bin")
        w.pick("blue_2")
        with self.assertRaises(TaskError):
            w.place_in_bin("red_bin")
        with self.assertRaises(TaskError):
            w.pick("red_1")                     # already holding
        w.place(0.40, 0.10)
        with self.assertRaises(TaskError):
            w.pick("red_1")                     # cannot pick out of a bin
        w.pick("blue_2")
        with self.assertRaises(TaskError):
            w.stack_on("red_1")                 # cannot stack inside a bin


class Safety(unittest.TestCase):
    def setUp(self):
        self.world = World()

    def assert_refused(self, action):
        before = json.dumps(self.world.state())
        with self.assertRaises(SafetyError) as caught:
            action()
        self.assertEqual(json.dumps(self.world.state()), before, "a refused command must not change anything")
        return str(caught.exception)

    def test_workspace_bounds(self):
        for x, y in ((-0.01, 0.3), (1.01, 0.3), (0.5, -0.01), (0.5, 0.61), (5.0, 5.0)):
            self.assertIn("outside the workspace", self.assert_refused(lambda: self.world.move_to(x, y)))

    def test_target_inside_keep_out_zone(self):
        self.assertIn("inside keep-out zone", self.assert_refused(lambda: self.world.move_to(0.60, 0.40)))
        self.world.pick("red_1")
        self.assertIn("inside keep-out zone", self.assert_refused(lambda: self.world.place(0.60, 0.40)))

    def test_path_through_keep_out_zone(self):
        w = self.world
        w.pick("red_2")                         # at (0.35, 0.45)
        message = self.assert_refused(lambda: w.place_in_bin("blue_bin"))
        self.assertIn("crosses keep-out zone 'operator_zone'", message)
        self.assertIn("move_to", message)       # it says how to recover
        # Going round below the zone works.
        w.move_to(0.50, 0.10)
        w.move_to(0.75, 0.10)
        w.place_in_bin("blue_bin")
        self.assertEqual(w.blocks["red_2"].in_bin, "blue_bin")

    def test_passing_beside_the_zone_is_allowed(self):
        self.world.pick("red_1")                # at y = 0.15, below the zone's y = 0.20 edge
        self.world.place_in_bin("red_bin")
        self.assertEqual(self.world.blocks["red_1"].in_bin, "red_bin")

    def test_table_edge(self):
        self.world.pick("red_1")
        self.assertIn("edge", self.assert_refused(lambda: self.world.place(0.01, 0.3)))

    def test_emergency_stop_latches(self):
        w = self.world
        w.pick("red_1")
        w.emergency_stop("operator reached in")
        self.assertTrue(w.state()["emergency_stop"]["engaged"])
        self.assertEqual(w.state()["emergency_stop"]["reason"], "operator reached in")
        for action in (lambda: w.move_to(0.3, 0.1), lambda: w.place(0.4, 0.1), lambda: w.place_in_bin("red_bin"),
                       lambda: w.stack_on("green_1"), lambda: w.pick("blue_2")):
            self.assertIn("Emergency stop is engaged", self.assert_refused(action))
        self.assertIn("confirm must be true", self.assert_refused(lambda: w.reset_emergency_stop(False)))
        w.emergency_stop("again")               # stopping twice is fine
        w.reset_emergency_stop(True)
        self.assertFalse(w.estop_engaged)
        w.place(0.40, 0.10)                     # and it still holds what it held
        self.assertEqual((w.blocks["red_1"].x, w.blocks["red_1"].y), (0.40, 0.10))

    def test_reset_when_not_engaged_is_harmless(self):
        self.assertIn("not engaged", self.world.reset_emergency_stop(True))
        self.assertIn("not engaged", self.world.reset_emergency_stop(False))


class SortingTask(unittest.TestCase):
    def test_a_full_sort_by_colour(self):
        w = World()
        self.assertFalse(w.sorted_by_color())
        w.pick("red_1")
        w.place_in_bin("red_bin")
        w.move_to(0.75, 0.10)                   # back round the zone
        w.move_to(0.50, 0.10)
        w.pick("red_2")
        w.move_to(0.50, 0.10)
        w.place_in_bin("red_bin")
        w.move_to(0.50, 0.10)
        w.pick("blue_2")
        w.move_to(0.75, 0.10)
        w.place_in_bin("blue_bin")
        w.move_to(0.75, 0.10)
        w.move_to(0.50, 0.10)
        w.pick("blue_1")
        w.move_to(0.50, 0.10)
        w.move_to(0.75, 0.10)
        self.assertFalse(w.sorted_by_color())
        w.place_in_bin("blue_bin")
        self.assertTrue(w.sorted_by_color())
        self.assertEqual(w.blocks["green_1"].in_bin, None)      # green has no bin and stays put
        self.assertEqual(w.refusals, 0)


class Rendering(unittest.TestCase):
    def test_picture_of_the_start_scene(self):
        from robot_mcp.render import render_scene
        picture = render_scene(World().state())
        lines = picture.splitlines()
        self.assertEqual(len(lines), 17)
        self.assertTrue(all(len(line) == 52 for line in lines))
        self.assertEqual(picture.count("R"), 2)
        self.assertEqual(picture.count("B"), 2)
        self.assertEqual(picture.count("G"), 1)
        self.assertEqual(picture.count("@"), 1)
        self.assertIn("x", picture)
        self.assertIn(":", picture)

    def test_blocks_in_bins_and_in_the_gripper(self):
        from robot_mcp.render import render_scene
        w = World()
        w.pick("red_1")
        self.assertEqual(render_scene(w.state()).count("R"), 1)      # the held block is under the gripper
        w.place_in_bin("red_bin")
        w.move_to(0.75, 0.10)
        self.assertEqual(render_scene(w.state()).count("R"), 2)


class Schema(unittest.TestCase):
    XY = {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number", "minimum": 0, "maximum": 1}},
          "required": ["x", "y"], "additionalProperties": False}

    def test_accepts_good_values(self):
        self.assertEqual(validate({"x": 1, "y": 0.5}, self.XY), [])
        self.assertEqual(validate({}, {"type": "object", "properties": {}}), [])
        self.assertEqual(validate({"flag": True}, {"type": "object", "properties": {"flag": {"type": "boolean"}}}), [])

    def test_reports_each_problem(self):
        self.assertTrue(any("missing required field 'y'" in p for p in validate({"x": 1}, self.XY)))
        self.assertTrue(any("unknown field 'z'" in p for p in validate({"x": 1, "y": 0, "z": 2}, self.XY)))
        self.assertTrue(any("arguments.x must be a number" in p for p in validate({"x": "1", "y": 0}, self.XY)))
        self.assertTrue(any("at most 1" in p for p in validate({"x": 1, "y": 3}, self.XY)))
        self.assertTrue(any("at least 0" in p for p in validate({"x": 1, "y": -3}, self.XY)))
        self.assertTrue(any("must be an object" in p for p in validate([1, 2], self.XY)))

    def test_booleans_are_not_numbers_and_numbers_are_not_booleans(self):
        self.assertTrue(validate({"x": True, "y": 0}, self.XY))
        self.assertTrue(validate(1, {"type": "boolean"}))
        self.assertTrue(validate(1.5, {"type": "integer"}))
        self.assertEqual(validate(3, {"type": "integer"}), [])

    def test_strings_enums_and_non_finite_numbers(self):
        self.assertTrue(validate("", {"type": "string", "minLength": 1}))
        self.assertEqual(validate("a", {"type": "string", "minLength": 1}), [])
        self.assertTrue(validate("c", {"type": "string", "enum": ["a", "b"]}))
        self.assertTrue(validate(float("nan"), {"type": "number"}))
        self.assertTrue(validate(float("inf"), {"type": "number"}))
        with self.assertRaises(ValueError):
            validate([], {"type": "array"})


if __name__ == "__main__":
    unittest.main()
