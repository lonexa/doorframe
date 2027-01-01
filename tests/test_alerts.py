from dataclasses import replace

from doorframe.alerts import AlertBoard, Sighting
from doorframe.config import Rule

ANYONE = Rule(labels=("person",), hold=20, max_seconds=300)
VISITOR = Sighting("1", "front_door", "person", score=0.8)


def shown(board, now):
    return [a.id for a in board.showing(now)]


def test_a_person_shows_until_a_while_after_they_leave():
    board = AlertBoard([ANYONE])
    board.sighting(VISITOR, 0)
    assert shown(board, 0) == ["1"] and shown(board, 60) == ["1"]
    board.sighting(replace(VISITOR, over=True), 60)
    assert shown(board, 79) == ["1"]
    assert shown(board, 80) == []


def test_no_rule_no_alert():
    board = AlertBoard([ANYONE])
    board.sighting(replace(VISITOR, label="cat"), 0)
    assert shown(board, 0) == []


def test_every_part_of_a_rule_has_to_fit():
    rule = Rule(labels=("person",), cameras=("front_door",), zones=("porch",), min_score=0.7, when="night")
    fits = replace(VISITOR, zones=frozenset({"porch", "path"}))
    for sighting, daylight, expected in (
            (fits, False, 1), (fits, True, 0), (replace(fits, camera="yard"), False, 0),
            (replace(fits, zones=frozenset({"path"})), False, 0), (replace(fits, score=0.6), False, 0)):
        board = AlertBoard([rule], daylight=lambda d=daylight: d)
        board.sighting(sighting, 0)
        assert len(shown(board, 0)) == expected


def test_the_first_rule_that_fits_wins():
    board = AlertBoard([Rule(cameras=("front_door",), hold=5, chime="never"), ANYONE])
    board.sighting(VISITOR, 0)
    alert = board.showing(0)[0]
    assert alert.hold == 5 and not alert.chime


def test_someone_who_only_later_reaches_the_zone_counts_then():
    board = AlertBoard([Rule(zones=("porch",))])
    board.sighting(VISITOR, 0)
    assert shown(board, 0) == []
    board.sighting(replace(VISITOR, zones=frozenset({"porch"})), 5)
    assert shown(board, 5) == ["1"]


def test_a_car_gives_the_screen_back_once_parked_and_takes_it_again_when_it_leaves():
    board = AlertBoard([Rule(labels=("car",), hold=10)])
    car = Sighting("c", "driveway", "car")
    board.sighting(car, 0)
    board.sighting(replace(car, moving=False), 5)
    assert shown(board, 14) == ["c"] and shown(board, 15) == []
    board.sighting(car, 3000)
    assert shown(board, 3000) == ["c"]


def test_a_car_that_was_already_parked_is_not_news():
    board = AlertBoard([Rule(labels=("car",))])
    board.sighting(Sighting("c", "driveway", "car", moving=False), 0)
    assert shown(board, 0) == []


def test_someone_who_stays_does_not_keep_the_screen_forever():
    board = AlertBoard([replace(ANYONE, max_seconds=120)])
    board.sighting(VISITOR, 0)
    board.sighting(VISITOR, 119)
    assert shown(board, 119) == ["1"] and shown(board, 120) == []
    board.tidy(130)
    board.sighting(VISITOR, 131)
    assert shown(board, 131) == []


def test_dismissing_hides_this_visitor_but_not_the_next():
    board = AlertBoard([ANYONE])
    board.sighting(VISITOR, 0)
    assert board.dismiss(1) == 1
    board.tidy(2)
    board.sighting(VISITOR, 3)
    assert shown(board, 3) == []
    board.sighting(replace(VISITOR, id="2"), 4)
    assert shown(board, 4) == ["2"]


def test_the_chime_rings_once_per_visitor_and_not_too_often():
    board = AlertBoard([ANYONE], cooldown=60)
    board.sighting(VISITOR, 0)
    board.sighting(replace(VISITOR, id="2"), 30)      # Frigate lost track and started again
    board.sighting(replace(VISITOR, id="3", camera="yard"), 31)
    board.sighting(replace(VISITOR, id="4"), 61)
    assert {a.id: a.chime for a in board.showing(61)} == {"1": True, "2": False, "3": True, "4": True}


def test_quiet_hours_silence_all_but_always():
    for chime, expected in (("day", False), ("always", True), ("never", False)):
        board = AlertBoard([replace(ANYONE, chime=chime)], quiet=lambda: True)
        board.sighting(VISITOR, 0)
        assert board.showing(0)[0].chime is expected


def test_whoever_left_during_a_lost_connection_is_let_go():
    board = AlertBoard([ANYONE])
    board.sighting(VISITOR, 0)
    board.sighting(replace(VISITOR, id="2"), 0)
    board.message("Doorbell", "", "", 100, "never", 0)
    board.still_there({"2"}, 10)
    assert shown(board, 40) == ["2", "message-1"]


def test_messages_run_out_and_are_forgotten():
    board = AlertBoard([])
    board.message("Dinner", "", "", 30, "day", 0)
    assert shown(board, 29) and not shown(board, 30)
    board.tidy(31)
    assert not board.alerts


def test_finished_sightings_do_not_pile_up():
    board = AlertBoard([ANYONE])
    for n in range(50):
        board.sighting(replace(VISITOR, id=str(n)), n)
        board.sighting(replace(VISITOR, id=str(n), over=True), n)
    board.tidy(5000)
    assert not board.alerts and not board.chimed
