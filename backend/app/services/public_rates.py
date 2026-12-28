"""Truck prices published on Indian freight platforms, read on 28 December 2026. They are asking prices for anyone, not Godrej's contracts.

Truck: 32 ft single-axle container (SXL, 7 to 9 tonnes), the size the truck loads in Data > Prices fit. Price for one trip, one way, in rupees.
GST and loading are not included; the platforms do not all say whether toll is.

Where from (all "market level", see below):
  raaho    raaho.in/rates                         fr8      fr8.in route and city pages          trukky   trukky.com route pages
  tg       truckguru.co.in route and city pages, toll included. On the routes that raaho or fr8 also publish its prices are about 1.3 times theirs,
           so where it is the only source its price is divided by 1.3.

kind "near":   published for the market city nearest to the plant (up to about 150 km away), plus Rs 45 for every extra km (raaho gives Rs 41 to 51).
kind "worked": nobody publishes this route. It is worked out from published ones as the note says, so it is less certain.
A truck pays very different prices in the two directions: into Guwahati costs about Rs 57 a km, out of it about Rs 20. A flat price per km cannot show that.
"""
READ_ON = "28 Dec 2026"
PLANTS = {"Chengalpattu": (12.69, 79.98), "Pondicherry": (11.99, 79.63), "Baddi": (30.96, 76.79), "Malanpur": (26.37, 78.27), "Guwahati": (26.14, 91.74)}
CITIES = {"Mumbai": (19.08, 72.88), "Delhi": (28.61, 77.21), "Kolkata": (22.57, 88.36), "Chennai": (13.08, 80.27), "Bengaluru": (12.97, 77.59), "Hyderabad": (17.39, 78.49), "Ahmedabad": (23.02, 72.57), "Guwahati": (26.14, 91.74), "Lucknow": (26.85, 80.95)}

# plant -> city -> (road km, rupees a truck, kind, note)
RATES: dict[str, dict[str, tuple[int, int, str, str]]] = {
    "Chengalpattu": {
        "Mumbai": (1335, 46000, "near", "Chennai to Mumbai: fr8 46,000 (45,000 to 49,250)"), "Delhi": (2245, 77500, "near", "Chennai to Delhi: raaho 75,000; plus 55 km"),
        "Bengaluru": (320, 25250, "near", "Chennai to Bengaluru: raaho 25,000, fr8 25,500"), "Hyderabad": (685, 36200, "near", "Chennai to Hyderabad: raaho 33,000, fr8 34,400; plus 55 km"),
        "Kolkata": (1720, 78500, "worked", "Larger truck Chennai to Kolkata (fr8 90,000 to 1,05,000) x 0.78; plus 55 km"), "Ahmedabad": (1850, 69000, "worked", "Chennai to Surat (tg 76,550 / 1.3), carried on to Ahmedabad per km"),
        "Lucknow": (1970, 67500, "worked", "Price per km of Chennai to Delhi"), "Guwahati": (2720, 135000, "worked", "Chennai to Kolkata plus Kolkata to Guwahati (raaho 56,000, fr8 57,200)"), "Chennai": (60, 9000, "worked", "Short trip, no published price")},
    "Pondicherry": {
        "Mumbai": (1395, 48700, "near", "Chennai to Mumbai: fr8 46,000; plus 60 km"), "Delhi": (2320, 81000, "near", "Chennai to Delhi: raaho 75,000; plus 130 km"),
        "Bengaluru": (310, 25250, "near", "Chennai to Bengaluru: raaho 25,000, fr8 25,500"), "Hyderabad": (760, 39500, "near", "Chennai to Hyderabad: raaho 33,000, fr8 34,400; plus 130 km"),
        "Kolkata": (1795, 82000, "worked", "Larger truck Chennai to Kolkata (fr8 90,000 to 1,05,000) x 0.78; plus 130 km"), "Ahmedabad": (1905, 71500, "worked", "Chennai to Surat (tg 76,550 / 1.3), carried on to Ahmedabad per km"),
        "Lucknow": (2075, 71000, "worked", "Price per km of Chennai to Delhi"), "Guwahati": (2795, 138500, "worked", "Chennai to Kolkata plus Kolkata to Guwahati (raaho 56,000, fr8 57,200)"), "Chennai": (150, 15000, "worked", "Mumbai short trips (tg 19,400 / 1.3)")},
    "Baddi": {
        "Bengaluru": (2480, 95300, "near", "Ambala to Bengaluru: raaho 91,000; plus 95 km"), "Chennai": (2480, 99300, "near", "Ambala to Chennai: raaho 95,000; plus 95 km"),
        "Kolkata": (1790, 86800, "near", "Ambala to Kolkata: raaho 82,500; plus 95 km"), "Hyderabad": (1890, 82300, "near", "Ambala to Hyderabad: raaho 78,000; plus 95 km"),
        "Delhi": (295, 20800, "near", "Ambala to Delhi: raaho 16,500; plus 95 km"), "Mumbai": (1700, 56000, "worked", "Karnal to Mumbai: raaho 47,500; plus 190 km"),
        "Lucknow": (845, 43000, "worked", "Chandigarh to Lucknow (tg 53,400 / 1.3), plus 40 km"), "Ahmedabad": (1190, 33000, "worked", "Price per km of Delhi to Ahmedabad (raaho 26,000)"),
        "Guwahati": (2020, 106000, "worked", "Price per km of Ambala to Kolkata, then Kolkata to Guwahati (raaho 56,000, fr8 57,200)")},
    "Malanpur": {
        "Delhi": (340, 14000, "worked", "Kanpur to Delhi: raaho 14,000, a longer trip in the same direction"), "Mumbai": (1240, 37700, "worked", "Price per km of Delhi to Mumbai (raaho 43,000, fr8 50,000) and Kanpur to Mumbai (raaho 36,000)"),
        "Kolkata": (1250, 62500, "worked", "Price per km of Delhi to Kolkata (raaho 74,000, fr8 75,100)"), "Chennai": (1870, 68700, "worked", "Price per km of Delhi to Chennai (raaho 80,500)"),
        "Bengaluru": (1830, 72000, "worked", "Price per km of Delhi to Bengaluru (raaho 84,500)"), "Hyderabad": (1260, 53800, "worked", "Price per km of Delhi (raaho 67,500) and Kanpur to Hyderabad (raaho 54,000)"),
        "Ahmedabad": (800, 22100, "worked", "Price per km of Delhi to Ahmedabad (raaho 26,000)"), "Lucknow": (340, 22000, "worked", "Larger truck Delhi to Lucknow (dnslogistic 37,750 to 43,000) x 0.8, per km"),
        "Guwahati": (1750, 94000, "worked", "Price per km of Delhi to Kolkata, then Kolkata to Guwahati (raaho 56,000, fr8 57,200)")},
    "Guwahati": {
        "Kolkata": (1000, 25250, "near", "raaho 26,000, fr8 24,500 (tg 40,000)"), "Delhi": (1910, 38100, "near", "raaho 38,000, trukky 37,264 to 39,225"),
        "Hyderabad": (2400, 51300, "worked", "Larger truck Guwahati to Hyderabad (raaho 85,500) x 0.6"), "Lucknow": (1420, 32000, "worked", "Between Guwahati to Patna (raaho 28,000, fr8 24,500) and to Delhi"),
        "Mumbai": (2725, 58000, "worked", "Price per km of Guwahati to Hyderabad"), "Ahmedabad": (2560, 55000, "worked", "Price per km of Guwahati to Hyderabad"), "Chennai": (2680, 57000, "worked", "Price per km of Guwahati to Hyderabad"),
        "Bengaluru": (2950, 62000, "worked", "Price per km of Guwahati to Hyderabad"), "Guwahati": (30, 7000, "worked", "Short trip, no published price")},
}
NEAR_DEG = 0.3        # a plant or city counts as the listed one within about 30 km, whatever it is called


def _match(table: dict, lat, lon) -> str | None:
    return next((n for n, (a, b) in table.items() if lat is not None and lon is not None and abs(a - lat) < NEAR_DEG and abs(b - lon) < NEAR_DEG), None)


def find(plat, plon, dlat, dlon) -> tuple[int, int, str, str] | None:
    p, c = _match(PLANTS, plat, plon), _match(CITIES, dlat, dlon)
    return RATES.get(p, {}).get(c) if p and c else None
