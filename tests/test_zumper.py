from casita import zumper


def test_as_number_accepts_list_scalars_and_strings():
    assert zumper._as_number(2) == 2.0
    assert zumper._as_number("2.5") == 2.5
    assert zumper._as_number([3, 2, 4], prefer="min") == 2.0
    assert zumper._as_number([3, 2, 4], prefer="max") == 4.0
    assert zumper._as_number(None) is None
    assert zumper._as_number([]) is None


def test_record_to_listing_handles_list_beds_baths():
    rec = {
        "listing_id": 123,
        "url": "/apartment-buildings/p123/foo",
        "min_price": [4200, 5100],
        "min_bedrooms": [2, 3],
        "min_bathrooms": [1.5, 2],
        "min_square_feet": [900, 1100],
        "lat": 37.78,
        "lng": -122.46,
        "address": "1 Demo St",
        "city": "San Francisco",
        "state": "CA",
        "image_ids": [],
    }
    L = zumper._record_to_listing(rec, "inner-richmond")
    assert L is not None
    assert L.price == 4200
    assert L.beds == 2.0
    assert L.baths == 1.5
    assert L.sqft == 900
