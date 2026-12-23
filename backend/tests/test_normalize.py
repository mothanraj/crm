from app.services.normalize import canonical_source, is_valid_phone, norm_phone, parse_excel_date  # noqa


def test_phone():
    assert norm_phone("p:+919995910299") == "9995910299"
    assert norm_phone("+919876543210") == "9876543210"
    assert is_valid_phone("9876543210")
    assert is_valid_phone("+91 9876543210")
    assert not is_valid_phone("+44 7911 123456")
    assert not is_valid_phone("+1 202 555 0123")
    assert not is_valid_phone("+971 50 123 4567")
    assert not is_valid_phone("4428123456")
    assert not is_valid_phone("12345")


def test_date_serial():
    from datetime import date, datetime
    d = parse_excel_date(46186)
    assert d is not None and d.year == 2026
    assert parse_excel_date(datetime(2025, 8, 12)) == date(2025, 8, 12)
    assert parse_excel_date("2025-08-12 00:00:00") == date(2025, 8, 12)
    assert parse_excel_date("2024-10-07") == date(2024, 10, 7)


def test_status_merge():
    from app.services.normalize import STATUS_ALIASES
    assert STATUS_ALIASES["not interested/spam"] == "Not Interested/Spam"


def test_canonical_source_variants():
    assert canonical_source("facebook/ instagram") == "Facebook/Instagram"
    assert canonical_source("Meta") == "Facebook/Instagram"
    assert canonical_source("refferal") == "Referral"
    assert canonical_source("") == "Others"


def test_car_count_rules():
    from app.services.normalize import normalize_car_count

    assert normalize_car_count("", "Two Post Stack Parking") == (2, None)
    assert normalize_car_count("4", "Tower Parking") == (4, None)
    assert normalize_car_count("3", "Tower Parking")[0] is None
    assert normalize_car_count("1", "Puzzle Parking")[0] is None
    assert normalize_car_count("3", "Puzzle Parking") == (3, None)
    assert normalize_car_count("5", "Pit Puzzle Parking") == (5, None)
    assert normalize_car_count("7", "car elevation") == (7, None)
    assert normalize_car_count("9", "Shuttle Parking") == (9, None)
    assert normalize_car_count("11", "ASRS Parking") == (11, None)
    assert normalize_car_count("3", "Two Post Stack Parking")[1]
    # Bike Parking: vehicles like cars before — even ≥2 (2 bikes = 1 unit).
    assert normalize_car_count("10", "Bike Parking") == (10, None)
    assert normalize_car_count("3", "Bike Parking")[0] is None
    assert "Bike Parking" in normalize_car_count("3", "Bike Parking")[1]
    assert normalize_car_count("1", "Bike Parking")[0] is None
    # Others: no unit minimums — blank stays blank, 1 and odd counts allowed.
    assert normalize_car_count("", "Others") == (None, None)
    assert normalize_car_count("1", "Others") == (1, None)
    assert normalize_car_count("7", "Others") == (7, None)
    assert normalize_car_count("0", "Others")[0] is None


def test_form_cars_bike_even_only_and_others_exempt():
    from app.api.leads import _validate_form_cars

    # Bike Parking: odd rejected with a Bike Parking message, even accepted.
    count, err = _validate_form_cars("3", "Bike Parking")
    assert count is None and "Bike Parking" in err and "even" in err
    assert _validate_form_cars("10", "Bike Parking") == (10, None)
    assert _validate_form_cars("1", "Bike Parking")[0] is None
    # Others: exempt from min-2/even rules.
    assert _validate_form_cars("", "Others") == (None, None)
    assert _validate_form_cars("1", "Others") == (1, None)
    assert _validate_form_cars("7", "Others") == (7, None)


def test_bike_and_others_pricing():
    from app.services.pricing import calc_lead_value, price_for_product

    assert price_for_product("Bike Parking") == 25000
    assert price_for_product("Others") == 500000
    # Bike: 10 vehicles (5 units of 2) × ₹25,000/vehicle = ₹2,50,000.
    r = calc_lead_value(10, 25000, product_name="Bike Parking")
    assert r["lead_value"] == 250000 and r["gst_amount"] == 45000
    # Others: ₹5,00,000 per vehicle × quantity; blank quantity = no value yet.
    r = calc_lead_value(5, 500000, product_name="Others")
    assert r["lead_value"] == 2500000 and r["base_value"] == 2500000 and r["gst_amount"] == 450000
    r = calc_lead_value(1, 500000, product_name="Others")
    assert r["lead_value"] == 500000 and r["gst_amount"] == 90000
    r = calc_lead_value(None, 500000, product_name="Others")
    assert r["lead_value"] is None and r["gst_amount"] is None
