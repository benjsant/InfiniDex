# Pipeline ETL

Le pipeline ETL extrait les données depuis plusieurs sources externes, les transforme, puis les charge dans PostgreSQL. Il tourne en **mode one-shot** via `pipeline.py` (Prefect disponible sous le profil `prefect`).

## Sources

| Source                            | Utilisée pour                                                   |
| --------------------------------- | --------------------------------------------------------------- |
| **PokeAPI** (REST)                | Stats de base, national dex IDs, learnsets TM/tutor             |
| **Wiki IF - pages spécifiques**   | Fusions, Move Experts, légendaires, tuteurs, mécaniques IF      |
| **Wiki IF - sous-pages Pokédex**  | 594 entrées `PokedexTable` + localisations (voir note ci-dessous) |
| **Poképédia** (MediaWiki + Scrapy)| Noms FR, learnsets Gen 7 (USUL)                                 |
| **GitHub PokeAPI/sprites**        | Sprites PNG statiques                                           |

## Stack

- Python 3.12 + [`uv`](https://github.com/astral-sh/uv) (lockfile + venv)
- `httpx` pour l'HTTP, `psycopg2-binary` + `sqlalchemy` pour la DB
- Parsers maison (wikitext) dans `etl/utils/wikitext.py`
- Scrapy pour les learnsets Pokepédia (projet `etl/pokepedia_scraper/`)

## Séquence d'exécution

L'orchestrateur [etl/pipeline.py](https://github.com/benjsant/InfiniDex/blob/main/etl/pipeline.py) enchaîne 38 étapes numérotées (résumées par groupes ci-dessous) :

| Étape | Script | Rôle |
|-------|--------|------|
| 1 | `extract_pokedex_if.py` | 594 Pokémon depuis le wiki IF (sous-pages `Pokédex/Hoenn/Classic` + `Pokédex/Kanto/Classic`) |
| 2a | `extract_stats_pokeapi.py` | Stats + name_fr + évolutions via PokeAPI |
| 2b | `extract_pokepedia_names.py` | Mapping name_en → slug Pokepédia + URL Gen 7 |
| 3 | `extract_moves_if.py` | ~660 moves + 121 TMs + 40 tuteurs + 57 Move Experts |
| 3b | `enrich_moves_fr.py` | name_fr + description_fr des moves via PokeAPI |
| 4 | `extract_abilities_if.py` | 183 talents depuis le wiki IF |
| 4b | `enrich_abilities_fr.py` | name_fr + description_fr des talents via PokeAPI |
| 5 | `extract_encounters_if.py` | Rencontres sauvages/statiques/légendaires |
| 6 | `scrapy if_movesets` | Learnsets Gen 7 depuis Pokepédia (USUL) |
| 7 | `transform_merge_movesets.py` | Fusion learnsets de base + overrides IF |
| 8 | `load_db.py` | Chargement de tout dans PostgreSQL |
| 8c–8f | `enrich_evolution_movesets.py` `fix_national_ids.py` `fix_stats_and_fr_names.py` `fix_pokemon_types.py` `fix_evolutions.py` `fix_form_pokemon.py` `fix_tms_from_pokeapi.py` | Correctifs canoniques post-import (re-sync stats/types/évolutions une fois les `national_id` corrigés, formes via slugs PokeAPI) |
| 9–9g | `seed_type_effectiveness.py` `load_encounters.py` `fix_pokemon_locations.py` `load_pokedex_locations.py` `load_locations_snapshot.py` `load_items.py` `load_move_tutors.py` `fix_tutors_from_pokeapi.py` `load_tm_locations.py` `fix_move_experts.py` | Enrichissements et localisations |
| 10–12 | `extract_sprites.py` `extract_triple_fusions.py` `load_triple_fusions.py` `load_sprite_credits.py` | Sprites, triple fusions, crédits |
| 13–14 | `clean_orphan_moves.py` `enrich_missing_abilities.py` | Nettoyage et complétion |

!!! note "Étape 9b-ter - `load_pokedex_locations.py`"
    Parse la sous-page `Pokédex/Hoenn/Classic` du wiki IF (`{{PokedexTable/Data|...}}`) pour extraire les localisations sauvages et quêtes manquantes. Utilise `ON CONFLICT DO NOTHING` - ne réécrit jamais les données prioritaires de `fix_pokemon_locations.py`. Lit le champ de localisation (paramètre 7) via `parse_template_calls`, qui gère nativement les `|` des liens wiki (`[[Page|Display]]`) et les paramètres nommés.

!!! warning "Restructuration du wiki (2026-07)"
    La page `Pokédex` du wiki IF est devenue un hub sans données : les entrées vivent dans `Pokédex/Hoenn/Classic`, le template a gagné un champ `form` en 4e position, et les marqueurs "Not in game" ont disparu (le flag `is_hoenn_only` est désormais dérivé de la différence Kanto/Hoenn). La restructuration a aussi remis la plupart des champs Location à `TBA` (436/572) - `load_pokedex_locations.py` ne récupère plus que ~7 tuples contre ~2 448 avant. L'étape 9b-quater (`load_locations_snapshot.py`) rejoue un snapshot committé de la table pré-restructuration (`etl/data/snapshots/pokemon_location_snapshot.json`, dump du 2026-07-13) en `ON CONFLICT DO NOTHING` : les données wiki vivantes gagnent toujours, le snapshot ne fait que combler les trous. Les deux scripts qui lisent cette page échouent désormais bruyamment s'ils parsent 0 entrée.

!!! note "Ajouts du wiki (2026-11)"
    12 Pokémon de plus (582 → 594 : Tritox, Malamandre, Sepiatop, Sepiatroce, Arkéapti, Aéroptéryx, Carapagos, Mégapagos, Rototaupe, Minotaupe, Spododo, Lampignon), absorbés sans modifier le parseur. Leurs lieux sont encore « TBA » sur le wiki.

!!! warning "Ajouts du wiki (2026-09)"
    Le wiki a ajouté 10 Pokémon (Sancoki et Tritosor Est/Ouest, Boréas, Fulguris, Démétéros et leurs formes Totémiques : 572 → 582). Trois conséquences corrigées :

    - **Paramètres nommés** : certaines lignes sautent les colonnes vides avec `7=Route 119`. La regex à arité fixe débordait au-delà du `}}` et avalait la ligne suivante (les deux Tritosor disparaissaient). Les lignes sont désormais lues par `etl/utils/wikitext.parse_template_calls`, qui applique la sémantique MediaWiki (positionnels puis nommés, jamais au-delà de l'appel).
    - **Collision de `national_id`** : `load_db.py` insère un numéro national provisoire égal à l'id IF. Sur une base existante, un nouveau Pokémon pouvait entrer en collision avec une ligne déjà corrigée (Boréas #577 contre Nucléos, vrai national 577). Le provisoire part à NULL s'il est déjà pris ; l'étape 8d attribue le bon.
    - **Deux conventions de forme** : colonne `form` (Sancoki « West ») ou forme dans le nom (« Tornadus (Therian) »). `fix_form_pokemon.py` couvre les deux et échoue si une forme n'est pas mappée.

    L'audit (check 2) ne bloque plus sur un Pokémon sans sprite de fusion quand **aucun** n'existe en amont (credits CSV) : les génies viennent d'arriver et n'ont pas encore été dessinés par la communauté. Il bloque toujours si des sprites existent en amont mais manquent en base.

!!! note "Étape 8e-ter - `fix_evolutions.py`"
    Re-fetch les chaînes d'évolution PokeAPI une fois les `national_id` corrigés par `fix_national_ids.py`. Nécessaire parce que `extract_stats_pokeapi.py` interroge PokeAPI par `if_id` (qui ne correspond au `national_id` que pour les 151 Kanto purs) - pour les 320 Pokémon post-Kanto, la chaîne récupérée appartient à la mauvaise espèce et n'est jamais ré-extraite sans ce script. Résolution slug-aware (`pokeapi_move_slug`) pour matcher correctement les noms à caractères spéciaux (`Mime Jr.` ↔ `mime-jr`, `Nidoran♀` ↔ `nidoran-f`, `Flabébé` ↔ `flabebe`). Idempotent.

## Diagramme de pipeline

```mermaid
flowchart TD
    subgraph SRC["Sources externes"]
        PA[PokeAPI\nREST JSON]
        WI[Wiki IF\nMediaWiki API]
        PK[Pokepédia\nMediaWiki API]
        GH[PokeAPI/sprites\nGitHub]
    end

    subgraph ETL["ETL - etl/scripts/"]
        direction TB
        S1[1. init_postgres.sql\ncréation des tables]
        S2[2. types + générations]
        S3[3. pokedex_if → 594 Pokémon]
        S4[4. abilities + pokemon_ability]
        S5[5. moves + learnsets\n~47 k pokemon_move]
        S6[6. évolutions]
        S7[7. fusion_sprite\n178 k lignes + créateurs]
        S8[8. triple_fusions]
        S9[9. locations + pokemon_location]
        S10[10. TMs + tm_location]
        S11[11. move_tutors + move_experts]
        FX[fix_*.py\ncorrectifs canoniques]
        AU[audit_db.py\nvérification cohérence]

        S1 --> S2 --> S3 --> S4 --> S5 --> S6
        S6 --> S7 --> S8 --> S9 --> S10 --> S11 --> FX --> AU
    end

    subgraph DB[(PostgreSQL 16)]
        T1[pokemon · move\nability · type]
        T2[fusion_sprite\n178 k sprites]
        T3[move_expert_move\npokemon_location]
    end

    PA -->|stats · national_id\nlearnsets · abilities| S3
    PA -->|TMs · tuteurs| S10
    WI -->|Move Experts\nfusions spéciales| S11
    PK -->|noms FR| FX
    GH -->|sprites PNG\n→ nginx sidecar| S7
    ETL --> DB

    style SRC fill:#1e2d40,color:#93c5fd
    style ETL fill:#1e3b2f,color:#6ee7b7
    style DB  fill:#2d1e3b,color:#c4b5fd
```

## Sprites : ajouts et redessins

`extract_sprites.py` ne se contente pas d'ajouter les sprites manquants. Les artistes redessinent régulièrement des sprites **sous le même nom de fichier** : la liste `CUSTOM_SPRITES` ne change pas, et l'ancienne logique « fichier présent → on saute » gardait l'ancien dessin indéfiniment, alors que `load_sprite_credits.py` créditait déjà le nouvel artiste.

Chaque planche a son ETag enregistré dans `data/spritesheet_etags.json` (état local, lié à `data/sprites/`, non versionné). À chaque extraction :

| Réponse du serveur | Effet |
| --- | --- |
| **304** (planche inchangée) | rien n'est téléchargé |
| **200** (planche modifiée, ou jamais vérifiée) | redécoupe de toute la planche, réécriture des seuls sprites dont les **pixels** diffèrent |
| **404** (planche pas encore publiée) | sprites comptés « en attente » (`pending-upstream`), rien n'est écrit : ils sont redemandés au run suivant |

Premier passage (septembre 2026) : 1 316 sprites redessinés rattrapés sur 429 planches, environ 22 min. Passages suivants : 178 045 sprites revalidés en ~2 min. Le manifeste est sauvegardé toutes les 25 planches ; en cas de corruption, il est ignoré et tout est revérifié. `--force` ignore le manifeste mais ne réécrit toujours que les pixels modifiés.

## Migrations de schéma

Pas d'outil de migration : `docker/init_postgres.sql` ne s'exécute que sur un volume vierge. Les évolutions de schéma vivent dans `etl/utils/schema.py` (instructions idempotentes `IF NOT EXISTS`, à ajouter sans jamais modifier les précédentes). `pipeline.py` les applique **à chaque démarrage**, y compris quand les données sont déjà chargées ; comme le backend attend la fin du conteneur ETL, une base existante est migrée avant que le backend ne lise les nouvelles colonnes. Toute nouvelle colonne s'ajoute aux deux endroits : `init_postgres.sql` (bases neuves) et `schema.py` (bases existantes), plus `backend/tests/fixtures/schema.sql` pour la CI.

## Lancer le pipeline

```bash
# Via Docker (recommandé)
docker compose run --rm etl

# Ou localement
cd etl && uv sync && uv run python etl/pipeline.py
```

!!! warning "Requiert la DB up"
    Le pipeline attend PostgreSQL via `docker/wait_for_db.py`. Lance d'abord `docker compose up -d db` si tu pars de zéro.

Pour forcer une réexécution complète (même si les données sont déjà chargées) :

```bash
docker compose run --rm etl python etl/pipeline.py --force
```

!!! warning "Recrée le backend après un rebuild"
    Le backend warm `_pokemon_cache` / `_fusion_cache` **au démarrage**.
    Après un re-run ETL (surtout `--force`), recrée-le pour qu'il recharge
    depuis la base reconstruite - sinon il sert des données périmées
    silencieusement :
    ```bash
    docker compose up backend -d --force-recreate
    ```

## Veille des sources

Les sources externes bougent sans prévenir, et toutes les casses du pipeline ont été découvertes par accident lors d'un rebuild. Deux mécanismes complémentaires, avec un partage des rôles net :

| | Détection (GitHub Actions) | Orchestration (Prefect) |
| --- | --- | --- |
| Quoi | `etl/scripts/check_sources.py` - 9 invariants réseau, aucune DB | `etl/flows/` - watchers qui déclenchent extraction et notifient Discord |
| Quand | cron hebdo `wiki-watch.yml` (lundi 06:00 UTC) + lancement manuel | planifié dans `prefect.yaml`, **suppose la stack Prefect allumée** |
| Coût | aucun, tourne dans le cloud | serveur + worker sous profil Compose `prefect` |

!!! warning "Un planificateur éteint ne planifie rien"
    Les flows Prefect étaient bien planifiés mais la stack n'a pas tourné entre mai et août 2026 : la sortie du jeu **6.8.0** (10 juillet) et le spritepack de juillet sont passés inaperçus. La détection vit donc désormais en CI, qui n'a rien besoin qu'on allume. Prefect reste pertinent pour ce qui doit agir (télécharger, écrire dans la base).

Les checks 8 et 9 comparent le live à des **fichiers committés**, ce qui les rend sans état et donc exécutables en CI :

- `data/game_version.txt` - version du jeu (`LATEST_GAME_RELEASE` du dépôt `pif-downloadables`). Une nouvelle version garde la veille rouge tant qu'on n'a pas passé la release en revue et bumpé le fichier.
- `data/sprites_baseline.txt` - nombre d'entrées de `CUSTOM_SPRITES` lors de la dernière extraction réussie, écrit automatiquement par `extract_sprites.py` (jamais si des téléchargements ont échoué : un état partiel ne doit pas prétendre être à jour). Un écart à la hausse signifie « nouveau spritepack », à la baisse « sprites retirés en amont » : dans les deux cas, relancer l'étape 10 (elle supprime aussi du disque les sprites qui ne sont plus listés, sauf si la liste paraît tronquée) puis l'étape 12, qui reconstruit `fusion_sprite` depuis le CSV de crédits.

!!! note "Planches pas encore publiées"
    `CUSTOM_SPRITES` liste parfois des sprites avant que le site n'ait rendu leur planche. En novembre 2026, les 478 sprites ayant pour tête l'un des 18 derniers Pokémon (n° 577 à 594) répondaient 404, y compris pour le jeu lui-même. Comme ces sprites bloquaient la référence, la veille est restée rouge du 5 octobre au 10 novembre pour des sprites que personne ne pouvait télécharger. Depuis, un 404 ne bloque plus la référence, sauf au-delà de 25 planches ou de 5 % du total : à ce stade, c'est une panne ou une URL déplacée, pas un retard de publication. Les vraies erreurs (réseau, 5xx, découpe) bloquent toujours.

```bash
# Sonde manuelle (cache HTTP désactivé pour taper le live)
docker compose run --rm --no-deps -e ETL_HTTP_CACHE_TTL_HOURS=0 etl \
  python -m etl.scripts.check_sources
```

## Patterns récurrents

### Cache HTTP partagé

Toutes les requêtes JSON (PokeAPI, MediaWiki) passent par `etl/utils/http.get_json`, qui met en cache les réponses sous `data/cache/http/` (TTL 24h, réglable via `ETL_HTTP_CACHE_TTL_HOURS`, `0` pour désactiver). Les mêmes ressources PokeAPI étant consommées par plusieurs étapes (2a, 8e, 8e-bis, 8e-quater, 14...), un rebuild ne les fetche plus qu'une fois - et un re-run dans les 24h ne touche quasiment plus le réseau. `prefetch_json(urls)` réchauffe le cache avec 6 workers avant les grosses boucles séquentielles. C'est aussi ce que demande la fair-use policy de PokeAPI : cacher localement.

Le crawl Pokepédia garde son propre cache HTTP scrapy (24h) et une politesse de ~2 req/s max (robots.txt respecté, User-Agent identifiable).

### Normalisation de noms

Les sources divergent sur quelques noms (ex : wiki IF écrit *Flaafy* au lieu de *Flaaffy*). Chaque parseur expose un dictionnaire d'alias + une fonction `norm()` qui strip espaces, `-`, `'`, `.` et lowercase pour matcher contre la DB.

```python
WIKI_POKEMON_ALIASES = {"flaafy": "flaaffy"}

def norm_pokemon(name: str) -> str:
    n = norm(name)
    return WIKI_POKEMON_ALIASES.get(n, n)
```

### Parsing de tables avec rowspan

Les Move Experts et plusieurs autres pages wiki utilisent `rowspan` pour factoriser les cellules partagées entre plusieurs lignes. Le parseur maison reconstruit la matrice complète avant d'extraire les données.

### Idempotence

Les scripts `fix_*.py` sont réexécutables : ils font du `UPSERT` (SQL `ON CONFLICT DO UPDATE`) ou un `DELETE` + `INSERT` pour les tables dont ils sont seuls responsables (`move_expert_move`).

## Voir aussi

- [Base de données](database.md) - schéma cible.
- [Roadmap](roadmap.md) - audit DB et mega-évolutions restent à traiter.
