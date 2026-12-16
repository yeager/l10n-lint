# Kontroll av källkodsreferenser

Kontrollen läser en JSON-ordlista med Lokalises nyckelnamn som nycklar.
Värdet är källtexten eller ett objekt med `source` och den råa svenska
översättningen `sv`. Ta med målens nycklar i samma ordlista. Hämta rå svenska
med Lokalises `disable_references=1`.

```bash
python3 scripts/l10n-reference-check/reference_check.py --project ha --check input.json
python3 scripts/l10n-reference-check/reference_check.py --project ma input.json
python3 -m unittest discover -s scripts/l10n-reference-check
```

Utan `--check` visar rapporten hur referenser ska hanteras före översättning.
En hel referens kan länkas till `target`. Inbäddade referenser måste bevaras
i den översatta texten. Med `--check` kontrolleras även svenska värden.
Saknade mål och cykler ger en felkod. Verktyget ändrar inga översättningar.

Använd `--plan-links` för att föreslå råa svenska nyckelreferenser där
källtexten består av en enda referens och den svenska texten avviker.
Planen innehåller nyckel, tidigare värde och föreslagen `translation`.
Målets svenska text och dess eventuella referenser måste redan vara giltiga.
Inbäddade referenser lämnas för språklig granskning.

```bash
python3 scripts/l10n-reference-check/reference_check.py --project ha --plan-links input.json > link-plan.json
```

Kontrollera råvärdet igen i Lokalise före en API-skrivning och läs tillbaka
både rått och upplöst värde efteråt. En ny körning kan föreslå nästa länk i
en kedja när dess mål har rättats.

Om källkoden har en bekräftat felaktig referens kan
`--reference-overrides overrides.json` användas vid granskning. Varje post
anger den exakta ursprungliga källtexten och den granskade målnyckeln.
Kontrollen avbryts om källtexten har ändrats eller målet saknas.
Detta ändrar inte källtexten i Lokalise. Använd endast manuellt verifierade
kopplingar, eftersom samma felaktiga källreferens kan ha olika avsedda mål.
