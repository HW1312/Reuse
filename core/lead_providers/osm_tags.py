"""Branchenwort → OSM-Tags. Eine Tabelle, keine Weichen.

Wie `core/supported_sites.py` ist das hier reine Datenpflege: eine Branche
ergänzen heisst, eine Zeile anzuhängen. Passt nichts, greift im Provider der
Namensfilter-Rückfall — es gibt also keinen Fall, in dem eine fehlende Zeile
zum Fehler wird.
"""

# (Suchwörter — gefaltet verglichen, OSM-Tags)
BRANCHEN = (
    (("zahnarzt", "zahnaerzte", "dentist", "dental", "kieferorthopaed"),
     ("amenity=dentist", "healthcare=dentist")),
    (("arzt", "aerzte", "praxis", "facharzt", "doctor", "medical", "hausarzt"),
     ("amenity=doctors", "healthcare=doctor")),
    (("tierarzt", "veterinaer", "veterinary"),
     ("amenity=veterinary",)),
    (("apotheke", "pharmacy", "pharmacie"),
     ("amenity=pharmacy",)),
    (("physiotherapie", "physio", "therapie"),
     ("healthcare=physiotherapist",)),
    (("doener", "kebab", "imbiss", "fastfood", "takeaway", "snack"),
     ("amenity=fast_food",)),
    (("restaurant", "gastronomie", "wirtshaus", "gasthaus", "beiz", "food",
      "pizzeria", "trattoria", "gaststaette"),
     ("amenity=restaurant",)),
    (("cafe", "kaffee", "bistro", "konditorei"),
     ("amenity=cafe",)),
    (("bar", "pub", "kneipe", "lounge"),
     ("amenity=bar", "amenity=pub")),
    (("hotel", "unterkunft", "pension", "gaestehaus", "accommodation"),
     ("tourism=hotel", "tourism=guest_house")),
    (("baeckerei", "bakery", "boulangerie"),
     ("shop=bakery",)),
    (("metzgerei", "fleischerei", "butcher"),
     ("shop=butcher",)),
    (("friseur", "coiffeur", "hairdresser", "barber"),
     ("shop=hairdresser",)),
    (("kosmetik", "beauty", "nagelstudio", "wellness"),
     ("shop=beauty", "shop=massage")),
    (("elektriker", "elektro", "elektrotechnik", "electrician", "elektroinstallation"),
     ("craft=electrician", "shop=electrical")),
    (("sanitaer", "installateur", "heizung", "plumber", "spengler"),
     ("craft=plumber", "craft=hvac")),
    (("maler", "painter", "gipser", "stuckateur"),
     ("craft=painter", "craft=plasterer")),
    (("schreiner", "tischler", "zimmerei", "carpenter", "holzbau"),
     ("craft=carpenter", "craft=joiner")),
    (("bau", "handwerk", "bauunternehm", "construction", "contracting", "hochbau"),
     ("craft=builder", "office=construction_company")),
    (("dachdecker", "bedachung", "roofer"),
     ("craft=roofer",)),
    (("garten", "gaertner", "landschaftsbau", "gardener"),
     ("craft=gardener", "shop=garden_centre")),
    (("immobilien", "makler", "estateagent", "realestate", "liegenschaft"),
     ("office=estate_agent",)),
    (("treuhand", "buchhaltung", "steuerberat", "accountant", "revision"),
     ("office=accountant", "office=tax_advisor")),
    (("anwalt", "rechtsanwalt", "kanzlei", "lawyer", "notar"),
     ("office=lawyer", "office=notary")),
    (("versicherung", "insurance"),
     ("office=insurance",)),
    (("it", "software", "edv", "informatik", "cloud", "webdesign", "agentur"),
     ("office=it", "office=company", "shop=computer")),
    (("autowerkstatt", "garage", "kfz", "carrepair", "autoservice"),
     ("shop=car_repair",)),
    (("autohaus", "autohandel", "cardealer"),
     ("shop=car",)),
    (("fahrschule", "drivingschool"),
     ("amenity=driving_school",)),
    (("optiker", "optician", "brillen"),
     ("shop=optician",)),
    (("blumen", "florist", "gaertnerei"),
     ("shop=florist",)),
    (("reinigung", "gebaeudereinigung", "cleaning", "putzinstitut"),
     ("shop=laundry", "office=cleaning")),
    (("umzug", "transport", "spedition", "logistik", "moving"),
     ("office=moving_company", "office=logistics")),
    (("fitness", "gym", "sportstudio"),
     ("leisure=fitness_centre",)),
)

# In diesen Schlüsseln steckt praktisch jedes Gewerbe — sie bilden den
# Rückfall, wenn kein Branchenwort passt.
RUECKFALL_SCHLUESSEL = ("shop", "office", "craft", "amenity", "healthcare")


def tags_fuer(begriff, falte):
    """OSM-Tags zu einem Suchbegriff — leer heisst: Namensfilter benutzen."""
    gefaltet = falte(begriff)
    if not gefaltet:
        return ()
    for woerter, tags in BRANCHEN:
        if any(w in gefaltet or gefaltet in w for w in woerter):
            return tags
    return ()
