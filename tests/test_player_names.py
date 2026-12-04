from models.common import DEFAULT_DB, connect
from models.player_names import display_name


BROADCAST_NAMES = {
    "b61a3e1a": "Ross Taylor",
    "de8cce37": "VVS Laxman",
    "bcce309e": "Chaminda Vaas",
    "469ea22b": "Nuwan Kulasekara",
    "4c4fa80b": "Sachithra Senanayake",
    "ea0cdc12": "Ajantha Mendis",
    "9868bc75": "Jeevan Mendis",
    "0f12f9df": "Thisara Perera",
    "f21043a5": "Kusal Perera",
    "f708a0bc": "Brad Hogg",
    "2f9d0389": "Lockie Ferguson",
    "94253925": "Hanuma Vihari",
    "44a89551": "KS Bharat",
    "6b8eb6e5": "S Sreesanth",
    "e087956b": "Ben Stokes",
    "a343262c": "Joe Root",
    "ffe699c0": "Chris Jordan",
    "4c5d73db": "Chris Woakes",
    "92aeac25": "Alex Hales",
    "e86754b2": "Tom Curran",
    "c16d4035": "Sam Billings",
    "fe763256": "Venugopal Rao",
    "b720a5d6": "Ravi Teja",
    "1c2a64cd": "Ashish Reddy",
    "cdc6bdba": "Sandeep Warrier",
    "aaa1b522": "T Suman",
    "f842c2cf": "Michael Clarke",
    "caf69bf7": "Daniel Sams",
    "d8699ab7": "Matthew Hayden",
    "8fd1a8f5": "Dale Steyn",
    "3c6ffae8": "Yusuf Pathan",
    "508a1ea7": "Shaun Marsh",
    "4329fbb5": "Shane Watson",
    "f0f628c7": "Munaf Patel",
    "b5da6c24": "Parthiv Patel",
    "4663bd23": "Tim Seifert",
    "84d9c311": "Ashutosh Sharma",
    "e5437608": "George Linde",
    "e4cdf230": "Anukul Roy",
    "ba6b2f91": "Raj Bawa",
    "034b4b7d": "VRV Singh",
    "94eac556": "Clint McKay",
    "67af6f81": "Ray Price",
    "c64c2443": "Syed Mohammad",
}


def test_ipl_broadcast_names():
    with connect(DEFAULT_DB) as db:
        rows = db.execute("SELECT player_id, name, full_name FROM players").fetchall()
    assert len(rows) == 809

    names = {}
    for player_id, scorecard_name, legal_name in rows:
        name = display_name(player_id, legal_name, scorecard_name)
        words = name.casefold().split()
        assert words and len(words) == len(set(words)), (player_id, legal_name, name)
        names[player_id] = name

    assert {player_id: names[player_id] for player_id in BROADCAST_NAMES} == BROADCAST_NAMES
    assert display_name("", "Clinton McKay") == "Clint McKay"
    assert display_name("", "Raymond Price") == "Ray Price"
    for player_id, _, legal_name in rows:
        if player_id in BROADCAST_NAMES:
            assert display_name(player_id, legal_name) == BROADCAST_NAMES[player_id]
