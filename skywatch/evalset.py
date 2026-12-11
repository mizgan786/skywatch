"""Hand-written evaluation data. Captions are deliberately phrased differently from the simulator's
own text, include negatives and typos, and a few known-hard cases that the current detector misses.
Expected items are (kind, type) plus optional zone / role / activity / plate / count."""

F = lambda text, expect, tags=(): dict(text=text, expect=expect, tags=list(tags))
D = lambda kind, type, **kw: dict(kind=kind, type=type, **kw)

FRAME_CASES = [
    # --- vehicles
    F("A blue Ford F150 is parked near the garage.", [D("vehicle", "truck", zone="garage", activity="parked")], ["vehicle", "paraphrase"]),
    F("White van pulls into the parking lot.", [D("vehicle", "van", zone="parking_lot", activity="entering")], ["vehicle", "paraphrase"]),
    F("Red sedan driving out through the main gate.", [D("vehicle", "car", zone="main_gate", activity="exiting")], ["vehicle"]),
    F("Black SUV idling at the loading dock.", [D("vehicle", "car", zone="loading_dock", activity="parked")], ["vehicle"]),
    F("Motorcycle parked beside the main building.", [D("vehicle", "motorcycle", zone="main_building")], ["vehicle"]),
    F("Silver Toyota Hilux enters the property, plate KA05MN7788.", [D("vehicle", "truck", plate="KA05MN7788")], ["vehicle", "plate"]),
    F("Two trucks waiting at the main gate.", [D("vehicle", "truck", zone="main_gate", count=2)], ["vehicle", "count"]),
    F("Forklift moving near the loading dock.", [D("vehicle", "forklift", zone="loading_dock")], ["vehicle"]),
    F("An ambulance arrives at the main gate.", [D("vehicle", "emergency", zone="main_gate", role="emergency")], ["vehicle", "emergency"]),
    F("Police car parked outside the main gate.", [D("vehicle", "emergency", zone="main_gate", role="emergency")], ["vehicle", "emergency"]),
    F("Grey Honda Civic stationary in parking lot.", [D("vehicle", "car", zone="parking_lot", activity="parked")], ["vehicle"]),
    F("Delivery truck backing into the loading bay.", [D("vehicle", "truck", zone="loading_dock")], ["vehicle", "paraphrase"]),
    # --- people
    F("Security guard walking near the garage.", [D("person", "person", zone="garage", role="guard", activity="walking")], ["person"]),
    F("A man in a black jacket stands at the main gate.", [D("person", "person", zone="main_gate", activity="standing")], ["person", "paraphrase"]),
    F("Woman carrying a package near the main building.", [D("person", "person", zone="main_building", activity="carrying")], ["person"]),
    F("Two workers in yellow vests unloading boxes at the loading dock.", [D("person", "person", zone="loading_dock", role="staff", activity="loading", count=2)], ["person", "count"]),
    F("Delivery person arrives at the main gate with a parcel.", [D("person", "person", zone="main_gate", role="delivery", activity="entering")], ["person"]),
    F("Intruder climbing over the rear fence.", [D("person", "person", zone="rear_fence", role="suspect", activity="climbing")], ["person", "threat"]),
    F("Person lying motionless near the parking lot.", [D("person", "person", zone="parking_lot", activity="down")], ["person", "threat"]),
    F("Group of three people walking toward the garage.", [D("person", "person", zone="garage", activity="walking", count=3)], ["person", "count"]),
    F("Visitor waiting at the main gate.", [D("person", "person", zone="main_gate", role="visitor", activity="standing")], ["person"]),
    F("Technician inspecting the loading dock.", [D("person", "person", zone="loading_dock", role="staff")], ["person"]),
    F("Man in a hoodie loitering around the storage yard.", [D("person", "person", zone="storage_yard", activity="loitering")], ["person", "threat"]),
    F("Person with face covered trying the door of the main building.", [D("person", "person", zone="main_building", activity="tampering")], ["person", "threat"]),
    F("Someone running across the parking lot.", [D("person", "person", zone="parking_lot", activity="running")], ["person"]),
    F("Person photographing the compound from the fence.", [D("person", "person", activity="photographing")], ["person", "threat"]),
    F("Child playing near the garage.", [D("person", "person", zone="garage")], ["person"]),
    F("Firefighters entering the main building.", [D("person", "person", zone="main_building", role="emergency", activity="entering")], ["person", "emergency"]),
    # --- animals and hazards
    F("A dog wandering near the parking lot.", [D("animal", "dog", zone="parking_lot")], ["animal"]),
    F("Monkeys on the roof of the warehouse.", [D("animal", "monkey", zone="main_building", count=2)], ["animal", "count"]),
    F("Cow standing at the main gate.", [D("animal", "cow", zone="main_gate")], ["animal"]),
    F("Smoke coming from the storage yard.", [D("hazard", "smoke", zone="storage_yard")], ["hazard"]),
    F("Fire visible in the garage.", [D("hazard", "fire", zone="garage")], ["hazard"]),
    F("Oil spill near the loading dock.", [D("hazard", "spill", zone="loading_dock")], ["hazard"]),
    F("Hole in the fence near the rear boundary.", [D("hazard", "fence_damage", zone="rear_fence")], ["hazard", "threat"]),
    F("Abandoned suitcase near the main gate.", [D("hazard", "unattended_object", zone="main_gate")], ["hazard", "threat"]),
    F("Garage door left open.", [D("hazard", "open_entry", zone="garage")], ["hazard"]),
    F("Two vehicles collided in the parking lot.", [D("vehicle", "vehicle", zone="parking_lot", count=2), D("hazard", "collision", zone="parking_lot")], ["hazard", "multi"]),
    F("Person with a knife at the main gate.", [D("person", "person", zone="main_gate"), D("hazard", "weapon", zone="main_gate")], ["hazard", "threat", "multi"]),
    # --- nothing to see
    F("No activity detected.", [], ["negative"]),
    F("The parking lot is empty.", [], ["negative"]),
    F("All clear at the rear fence.", [], ["negative"]),
    F("Nothing unusual at the main gate.", [], ["negative"]),
    F("Drone passing over the storage yard, no people or vehicles.", [], ["negative"]),
    F("Gate closed and quiet.", [], ["negative"]),
    F("Clear skies, good visibility.", [], ["negative"]),
    F("Person no longer visible.", [], ["negative"]),
    # --- typos
    F("Persn loiterng near main gate.", [D("person", "person", zone="main_gate", activity="loitering")], ["typo"]),
    F("Intruder cliimbing the rear fence.", [D("person", "person", zone="rear_fence", role="suspect", activity="climbing")], ["typo"]),
    F("Seurity gaurd patroling near main buidling.", [D("person", "person", zone="main_building", role="guard", activity="patrolling")], ["typo"]),
    F("Unatended backpak near loading dock.", [D("hazard", "unattended_object", zone="loading_dock")], ["typo"]),
    # --- several things in one frame
    F("Blue Ford F150 parked at garage. Worker in hi-vis vest unloading boxes.", [D("vehicle", "truck", zone="garage", activity="parked"), D("person", "person", role="staff", activity="loading")], ["multi"]),
    F("Dog and a person near the loading dock.", [D("animal", "dog", zone="loading_dock"), D("person", "person", zone="loading_dock")], ["multi"]),
    F("Two people and a truck at the main gate.", [D("person", "person", zone="main_gate", count=2), D("vehicle", "truck", zone="main_gate")], ["multi"]),
    F("Hooded person near rear fence while a dog sits by the garage.", [D("person", "person", zone="rear_fence"), D("animal", "dog", zone="garage")], ["multi"]),
    F("Security guard talks to a delivery person at the main gate.", [D("person", "person", zone="main_gate", role="guard"), D("person", "person", zone="main_gate", role="delivery")], ["multi", "known-hard"]),
    F("Fire truck at main gate, firefighters walking toward storage yard.", [D("vehicle", "emergency", zone="main_gate"), D("person", "person", zone="storage_yard", role="emergency")], ["multi", "known-hard"]),
]

# ------------------------------------------------------------- alert behaviour
def S(name, frames, expect, tags=()):
    return dict(name=name, frames=frames, expect=expect, tags=list(tags))

def fr(t, text=None, loc=None, tel=None):
    return dict(t=t, text=text, loc=loc, tel=tel)

def A(t, rule, sev):
    return dict(t=t, rule=rule, sev=sev)

SCENARIO_CASES = [
    S("Loiterer at the gate at midnight", [fr("00:01", "Person in dark hoodie loitering near main gate.", "main gate")], [A("00:01", "SEC-01", "high")], ["time-of-day"]),
    S("Same loiterer at noon is only a warning", [fr("12:00", "Person in dark hoodie loitering near main gate.", "main gate")], [A("12:00", "SEC-01", "warning")], ["time-of-day"]),
    S("Guard on rounds at night", [fr("02:00", "Security guard in uniform patrolling near main gate.", "main gate")], [], ["false-positive"]),
    S("Worker unloading in business hours", [fr("10:00", "Worker in hi-vis vest unloading boxes at loading dock.", "loading dock")], [], ["false-positive"]),
    S("Delivery truck arrives in business hours", [fr("09:00", "White Tata Ace enters through main gate, plate MH12AB3344.", "main gate")], [], ["false-positive"]),
    S("Unknown car in the car park at night", [fr("23:30", "Grey Honda Civic parked at parking lot.", "parking lot")], [A("23:30", "SEC-05", "high")], ["time-of-day"]),
    S("Fence climber by day is still critical", [fr("14:00", "Intruder climbing over the rear fence.", "rear fence")], [A("14:00", "SEC-04", "critical")], ["threat"]),
    S("Fire", [fr("10:00", "Flames visible in the garage.", "garage")], [A("10:00", "SAF-01", "critical")], ["safety"]),
    S("Smoke then fire escalates", [fr("10:00", "Smoke coming from the storage yard.", "storage yard"), fr("10:03", "Flames visible at storage yard.", "storage yard")],
      [A("10:00", "SAF-01", "high"), A("10:03", "SAF-01", "critical")], ["safety", "escalation"]),
    S("Person down", [fr("14:00", "Person lying motionless near the parking lot.", "parking lot")], [A("14:00", "SAF-02", "critical")], ["safety"]),
    S("Garage door open after hours only", [fr("12:00", "Garage door open at garage.", "garage"), fr("21:00", "Garage door open at garage.", "garage")], [A("21:00", "SAF-04", "warning")], ["time-of-day", "false-positive"]),
    S("Unattended bag escalates", [fr(f"15:{m}", "Unattended black backpack near parking lot.", "parking lot") for m in ("08", "09", "11", "12")],
      [A("15:08", "SEC-07", "warning"), A("15:11", "SEC-07", "high")], ["escalation"]),
    S("Stray dog", [fr("12:00", "Stray dog near loading dock.", "loading dock")], [A("12:00", "SAF-05", "info")], ["safety"]),
    S("Ambulance", [fr("15:00", "An ambulance arrives at the main gate.", "main gate")], [A("15:00", "SAF-06", "info")], ["safety"]),
    S("Second visit by the same truck", [fr("09:00", "Blue Ford F150 enters through main gate.", "main gate"), fr("09:30", "Blue Ford F150 leaves through main gate.", "main gate"),
                                         fr("11:00", "Blue Ford F150 enters through main gate.", "main gate")], [A("11:00", "SEC-06", "info")], ["memory"]),
    S("Drone battery warning then critical", [fr("10:00", tel=dict(battery=22)), fr("10:05", tel=dict(battery=12))], [A("10:00", "DRN-01", "warning"), A("10:05", "DRN-01", "critical")], ["drone"]),
    S("Drone leaves the geofence", [fr("10:00", tel=dict(x=120))], [A("10:00", "DRN-02", "critical")], ["drone"]),
    S("Anyone in the storage yard at 3am", [fr("03:00", "Person walking in storage yard.", "storage yard")], [A("03:00", "SEC-03", "critical")], ["time-of-day"]),
    S("Covered face at the gate at night", [fr("02:00", "Person with face covered standing at main gate.", "main gate")], [A("02:00", "SEC-02", "high")], ["threat"]),
    S("Weapon", [fr("10:00", "Man with a knife at the main gate.", "main gate")], [A("10:00", "SAF-03", "critical")], ["threat"]),
]
