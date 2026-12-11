from skywatch.detector import detect


def one(text, kind=None):
    d = detect(text)
    if kind:
        d = [x for x in d if x.kind == kind]
    assert len(d) == 1, [x.label for x in d]
    return d[0]


def test_vehicle_make_model_colour_plate():
    d = one("Blue Ford F150 enters through main gate, plate MH12XY4456.")
    assert (d.color, d.make, d.model, d.type) == ("blue", "Ford", "F150", "truck")
    assert d.label == "Blue Ford F150"
    assert d.plate == "MH12XY4456" and d.zone == "main_gate" and "entering" in d.activities


def test_person_garment_and_attribute_sentence():
    d = one("Person in dark hoodie loitering near main gate. Face partly covered.", "person")
    assert "hoodie" in d.garments and "face_covered" in d.attrs and d.activity == "loitering"


def test_zone_names_do_not_read_as_activities():
    assert one("Stray dog near loading dock").activities == []
    assert "parked" not in one("Person walking in parking lot").activities


def test_negative_statements_detect_nothing():
    assert detect("Patrol over Rear Fence: no people or vehicles visible.") == []
    assert detect("Person no longer visible; rear fence clear.") == []


def test_hazards():
    kinds = {d.type for d in detect("Flames visible inside garage, smoke spreading.")}
    assert {"fire", "smoke"} <= kinds
    assert one("Unattended black backpack near loading dock.").type == "unattended_object"
    assert one("Garage door open at garage.").type == "open_entry"


def test_fire_truck_is_not_a_fire():
    d = one("Fire truck arrives at main gate.")
    assert d.type == "emergency" and d.role == "emergency"


def test_tool_attaches_to_person_not_separate_object():
    ds = detect("Person in dark hoodie at rear fence, carrying ladder.")
    assert [d.kind for d in ds] == ["person"] and "tool:ladder" in ds[0].attrs


def test_two_entities_in_one_frame():
    ds = detect("Blue Ford F150 parked at garage. Worker in hi-vis vest unloading boxes.")
    assert {d.kind for d in ds} == {"vehicle", "person"}
    assert next(d for d in ds if d.kind == "person").role == "staff"


def test_frame_prefix_is_ignored():
    assert one("Frame 12: blue truck at gate").zone == "main_gate"
