# TraceAlphaViewer

## Espace de travail et rangement

Ouvrir `TraceAlphaViewer.code-workspace` dans VS Code (Fichier > Ouvrir l'espace de travail à partir du fichier). L'explorateur sépare Projet, Application Python, Outils et validations, Rapport web, Documentation et Traces locales. Les caches, dépendances, builds et anciens composants Rust sont masqués ; ils restent sur disque. Ces réglages sont propres à cet espace de travail.

Les traces terrain sont regroupées dans `traces-locales/`, à la racine du dépôt, et exclues de Git et des recherches courantes de cet espace. Les contrôles terrain utilisent ce dossier ; les scénarios fictifs restent dans les outils. Pour ouvrir une trace dans le viewer, sélectionner son nouvel emplacement. Sur un autre poste, créer ce dossier local si nécessaire ; aucune trace terrain n'est distribuée avec le dépôt.

Les sources, outils et commandes de lancement gardent leurs chemins habituels. Aucun cache, exécutable ou outil n'est supprimé par ce rangement.

TraceAlphaViewer est un viewer local Python/customtkinter pour traces Alpha `.old`.
Il restitue le schéma machine, les capteurs, le cycle des boîtes, les événements,
les diagnostics et la trace brute avec navigation cliquable. Les règles de
calcul des compteurs et des diagnostics figurent dans les
[diagnostics terrain](docs/referentiel-technique.md#diagnostics-terrain).

## Manuel utilisateur illustre

Pour decouvrir le logiciel sans connaitre les traces Alpha :

- [Guide HTML « Bien demarrer avec TraceAlphaViewer »](docs/manuel-utilisateur/index.html) : ouvrir le fichier local dans un navigateur, avec sommaire cliquable et captures expliquees.
- [Manuel PDF a partager ou imprimer](docs/manuel-utilisateur/Bien-demarrer-avec-TraceAlphaViewer.pdf).

Le guide couvre l'ouverture, les capteurs et couleurs, le player, la recherche
CIP, les references, les diagnostics, les evenements, les rapports et les
dossiers/CSV. Il comprend une prise en main en cinq minutes, trois exercices,
une fiche des commandes et un glossaire. Les treize captures utilisent des
donnees fictives ; les traces terrain restent locales. Pour distribuer la
version HTML hors connexion, conserver le dossier du manuel avec `assets`.

Pour reproduire les captures et reconstruire le PDF, sous Windows avec Pillow
et Edge (Chrome est accepte en fallback) :

```powershell
python -m pip install pillow
python TraceAlphaViewer\Tools\generate_user_manual.py --captures --pdf
```

Les illustrations utilisent les vrais widgets et les parcours sont verifies
pendant leur generation. Apres un changement d'interface, relire les reperes
du HTML et controler le PDF. Les donnees de demonstration et profils navigateur
sont crees dans `.trace_work`, puis nettoyes.

## Etat actuel

Le depot suit la derniere version utilisable sur `main`.

Comportement UI/runtime actuel :

- le demarrage charge les traces directement en mode precision complete (`min_dt=0.0`) ;
- l'ecran d'accueil n'a plus de selecteur de qualite ;
- le rendu du transfert T4 vers T5 reste aligne sous l'axe visuel de T4 jusqu'a l'arrivee d'un `X` T5 stable ;
- les traces `.old` et gros `.txt` restent locales et ne doivent pas etre poussees sur GitHub.

## Prerequis

- Windows
- Python 3.13+
- `customtkinter`
- `msgpack` uniquement pour les essais du moteur Rust facultatif

Tkinter est fourni par l'installation Python standard.

## Lancer l'application

Depuis la racine du depot :

```powershell
python TraceAlphaViewer\Main.py
```

Sous Windows, l'accueil accepte aussi le dépôt d'un fichier `.old` ou `.txt`.
Un fichier local déposé s'ouvre à son emplacement actuel. Le bouton
`Coller une trace ou une archive` et `Ctrl+V` importent une trace Alpha copiée dans l'Explorateur vers
`trace alpha/<pharmacie>/<date d’import>/Recuperation_001` sur le Bureau Windows réel, puis ouvrent la copie complète.
Le nom de pharmacie vient de l'identité cohérente des bases déclarées dans toute
la trace ; sans identité fiable, le sous-dossier est `Pharmacie non identifiée`.
Chaque nouvel import dans la même pharmacie le même jour reçoit le numéro
suivant (`Recuperation_002`, etc.) et conserve les noms des fichiers.

Le collage et le glisser-déposer acceptent également une archive ZIP ou RAR.
Une seule trace Alpha s’ouvre directement. Plusieurs traces ouvrent le catalogue.
Les traces Oméga de l’archive sont associées automatiquement, y compris dans
d’autres sous-dossiers de la récupération. Une fois l’extraction complète, le
lot Alpha et Oméga est conservé dans le dossier daté. L’archive originale reste en place.
Une copie de la base `BASEALPHA_...MDB` jointe à l’archive, ou posée à côté de la
trace, appuie le diagnostic sur la période ouverte : causes précisées dans chaque
scénario, erreurs en hausse, lectures par caméra. Elle est facultative.
Le RAR utilise le lecteur Windows lorsqu’il est disponible. Pour livrer un lecteur
avec l’EXE, définir `TRACE_ALPHA_LIBARCHIVE` avec le chemin absolu d’une version
Windows autonome de libarchive nommée `archive.dll` avant la construction.

Le collage accepte également les fichiers virtuels transmis par un fournisseur
de presse-papiers, notamment pour une réception via TeamViewer lorsque son
transfert de fichiers est disponible. Aucun chemin distant n'est supposé
accessible localement. La réception reste réactive et signale les transferts
indisponibles ou incomplets ; le texte brut et les sélections multiples sont refusés.
La compatibilité avec une session TeamViewer réelle reste à valider.

### Acceleration locale des calculs

Les calculs du parser, des references et des diagnostics peuvent etre compiles
depuis leurs sources Python avec Cython et Zig, sous CPython Windows 64 bits
avec GIL. Pour preparer cette acceleration sur le poste :

```powershell
.venv\Scripts\python TraceAlphaViewer\Tools\build_acceleration.py --bootstrap
.venv\Scripts\python TraceAlphaViewer\Tools\build_acceleration.py --check
```

La chaine est installee uniquement sous `build/python-acceleration`, sans
modifier Python ni le PATH utilisateur. Les extensions restent locales sous
`TraceAlphaViewer/bin/python-acceleration`, ignore par Git. Cette commande ne
reconstruit pas le viewer `.exe`. Le premier lancement de l'application ne
telecharge et ne compile rien.

Au demarrage, le lot actif doit correspondre aux sources, a la version de Python et aux
empreintes de toutes ses extensions. Sinon, l'application utilise les sources
Python ; relancer la commande de construction pour retrouver l'acceleration.
Les sources conservent les memes frames, analyses et fonctions du viewer.
Pour un controle comparatif, `TRACE_ALPHA_ACCELERATION=python` force les sources
Python dans le processus concerne. Une construction explicite ulterieure du
viewer peut embarquer le lot valide ; un lot present mais perime bloque ce
packaging jusqu'a sa reconstruction.

## Dossiers de traces par Alpha

`Ouvrir un dossier de traces` parcourt les sous-dossiers et presente les groupes
Alpha/pharmacie avant leur analyse. L'identite vient des noms complets des bases
`BASEALPHA_...MDB` et `BASEFIC...MDB` releves dans chaque fichier, sans utiliser
son nom ni sa date Windows. Par exemple, `BASEALPHA_#2025.031.MDB` avec
`BASEFIC1560LAHLOU.MDB` donne `Alpha 031 — Pharmacie Lahlou`.

Une identite incomplete ou contradictoire, un calendrier absent ou un
recouvrement ambigu garde le fichier isole sous `Identite a verifier`.
Les copies entieres strictement identiques, avec leurs en-tetes dates, sont
exclues du calcul et restent mentionnees dans le catalogue.

Selectionner un groupe prepare son viewer complet et son rapport commun.
Chaque fichier garde son propre cycle machine ; les boites et attentes ne
traversent pas les limites des fichiers. La navigation conserve le fichier et
la ligne d'origine. Fermer le viewer retrouve le catalogue et ses bilans deja
prepares. `Exporter CSV complet` analyse les groupes restants avant l'export.

Le catalogue et le parsing des dossiers utilisent Python, comme une trace seule.
Le moteur Rust reste disponible pour les comparaisons de performance, sans etre
requis au lancement. Pour preparer ce moteur experimental depuis les sources :

```powershell
python -m pip install msgpack
python TraceAlphaViewer\Tools\build_folder_engine.py --bootstrap --test
```

La chaine Windows GNU autonome reste dans `build/rust-toolchain`, sans modifier
le PATH utilisateur. Le binaire release est copie dans `TraceAlphaViewer/bin`.
Ces artefacts restent locaux et sont ignores par Git. Pour un essai explicite,
definir `TRACE_ALPHA_FOLDER_ENGINE=rust` dans le processus de lancement ; un moteur
absent ou incompatible produit alors une erreur. La valeur par defaut est `python`.

Essai local du 22 octobre 2026 sur les deux traces du groupe Martin : preparation
complete du bilan en 159,2 s avec Python, contre 164,4 s avec Rust (parsing,
conversion, stockage et analyses compris, hors affichage). Cette passe unique ne
demontre pas un gain global et ne constitue pas une garantie de performance.
Python reste donc le moteur par defaut. Comparaison reproductible :

```powershell
python TraceAlphaViewer\Tools\benchmark_folder_loading.py TraceAlphaViewer --group Martin --runs 3 --output build\folder-benchmark.json
```

## Executable Windows

Le fichier `dist/TraceAlphaViewer.exe` se lance par double-clic, sans installer
Python ni ouvrir PowerShell. Il contient le logo Alpha/convoyeur, les widgets
et le rapport web React. Les traces restent des fichiers externes : utiliser
`Ouvrir une trace` ou `Ouvrir un dossier` pour les choisir.

Les sessions temporaires du .exe sont creees dans
`%LOCALAPPDATA%/TraceAlphaViewer/.trace_work`, puis supprimees a la fermeture.
Le .exe peut etre copie seul sur un autre poste Windows 64 bits.

Pour reconstruire sous Windows, avec le rapport React deja construit :

```powershell
python -m pip install customtkinter pillow pyinstaller
python TraceAlphaViewer\Tools\build_exe.py
```

Le script vérifie le démarrage du binaire en arrière-plan. Le `.exe` et les
fichiers intermédiaires restent dans `dist/` et `build/`, ignorés par Git.
Voir la [recette de construction](docs/referentiel-technique.md#construction-et-catalogue).

Le logo est cree avec l'outil integre `imagegen`. Consigne de creation :
« Icone Windows TraceAlphaViewer : A angulaire, convoyeur avec deux boites,
signal de trace, tuile bleu marine, symbole turquoise et bleu, point diagnostic
ambre, sans texte, fond transparent autour de la tuile. »
Le PNG source et l'icone multi-resolution sont dans `TraceAlphaViewer/assets/`.
La [consigne exacte de creation](TraceAlphaViewer/assets/README.md) est conservee
avec ces deux fichiers.

## Compatibilite Alpha 1

Compatibilite Alpha 1 : les messages principaux de la trace gen1 examinee
sont reconnus, mais la qualification complete des diagnostics reste a faire.
Voir [les observations et limites Alpha 1](docs/compatibilite-alpha1.md).
Aucune correction automatique des mesures selon la generation n'est appliquee.

## Rapport web React

Les rapports sont conserves dans `Alpha reports` sur le Bureau Windows, classes
dans un sous-dossier par pharmacie. Le nom de chaque nouveau rapport contient
sa date et son heure de generation ; plusieurs rapports peuvent coexister.
Sans pharmacie fiable, le rangement utilise `Pharmacie non identifiée`.
Conserver avec chaque HTML son JSON, son manifeste et le dossier `_next`.

Le bouton `Rapport web` utilise le build statique React/Next si celui-ci existe.
Pour reconstruire le rapport web :

```powershell
cd TraceAlphaViewer\report_app
npm install
npm run build
```

Si le build React est absent, le generateur Python conserve un fallback HTML local.

Le rapport et ce secours partagent la synthèse, la navigation par zone et les
fiches de diagnostic. Le PDF de synthèse se télécharge directement.
`Voir dans AlphaViewer` rejoint un exemple dans sa trace source encore ouverte.
La liaison locale expire à la fermeture de la vue. Les fichiers enregistrés
restent consultables hors connexion.
Pour une meme vue, un nouveau clic sur `Rapport web` rouvre le rapport et sa
liaison locale sans recalculer les preuves. Une nouvelle trace ou des fichiers
de rapport supprimes imposent une nouvelle generation.
Le rapport se prépare automatiquement, puis est conservé dans `Alpha reports`.
Le bouton indique une attente si les fichiers sont encore en cours de préparation.
Voir la [préparation des rapports](docs/referentiel-technique.md#préparation-du-rapport-et-navigation-vers-les-preuves).

La légende du schéma indique les résultats de mesure T5 : bleu clair pour une
boîte non évaluée, vert pour une boîte conforme, orange pour une orientation
probable ou indécidable, violet pour un écart de longueur, turquoise pour la
largeur, jaune pour la hauteur, rouge pour plusieurs axes et rose pour une
largeur invalide avec C9 actif. Le survol affiche la référence et les mesures.
Le schéma garde sa taille native de 920 × 540 px.

Le **Bilan des mesures de la trace** présente les défauts sur les seules boîtes
comparables, avec les exclusions et les orientations à part. Des écarts de
`+6`, `-4` et `+9 mm` donnent une plage de `-4` à `+9 mm`, un décalage
moyen signé de `+3,7 mm` et une erreur moyenne de `6,3 mm`. Les critères de
comparaison et d'orientation figurent dans les
[mesures comparables](docs/referentiel-technique.md#mesures-comparables-et-orientations).
Les règles de répétition figurent dans les
[écarts de mesure](docs/referentiel-technique.md#preuves-et-répétition-des-écarts-de-mesure).

Dans **Trop petites / Trop grandes**, ouvrir une référence pour voir les boîtes
concernées, leur tableau BdD/Mesure Alpha/Écart et leurs preuves paginées.
**Voir dans AlphaViewer** rejoint l'état complet après les trois mesures.
Le détail reste consultable hors connexion. Le PDF montre une synthèse avec les
trois références aux plus grands écarts de chaque côté et pour chaque axe.

Les occurrences des problèmes et les journées robot commencent par les plus
récentes. La trace brute et le player gardent leur ordre chronologique. Les
règles communes au web et au PDF figurent dans la
[livraison des rapports](docs/referentiel-technique.md#livraison-des-rapports).

Les controles de navigateur et PDF necessitent `playwright`, Microsoft Edge et
`pypdfium2` dans l'environnement de validation, pas dans le logiciel livre.
`validate_all.py` reste en arriere-plan ; ajouter `--visual` seulement pour
autoriser les controles avec fenetres visibles. Les benchmarks restent aussi
masques sauf avec `--show`, y compris avec `--exercise-window`.
Le controle du binaire est exclu par defaut ; ajouter `--exe` apres une
reconstruction explicitement demandee, pour valider le binaire courant.

## Validation rapide

Compiler les modules principaux :

```powershell
python -m py_compile TraceAlphaViewer\Main.py TraceAlphaViewer\Models\state.py TraceAlphaViewer\Models\diagnostic.py TraceAlphaViewer\Models\diagnostic_report.py TraceAlphaViewer\Parser\trace_parser.py TraceAlphaViewer\Views\traceView.py TraceAlphaViewer\Widgets\machine_canvas.py TraceAlphaViewer\Widgets\diagnostic_panel.py
```

Points de controle visuel utiles avec les traces locales :

- autour de `09:03:36` a `09:03:39` : le transfert T4 vers T5 doit etre aligne sous T4 ;
- autour de `09:03:41` : `MAJ (BUTEE-T5) ... X:942` doit placer la boite cote butee ;
- autour de `09:03:45` : les boites `178372` et `178373` doivent etre separees visuellement sur T5.

## Raccourcis clavier

- `Left` / `Right` : frame precedente / suivante
- `Space` : lecture / pause
- `Home` / `End` : premiere / derniere frame
- `e` / `E` : incident ou erreur suivant / precedent

## Recherche par CIP

Les cartes `REFERENCE_ABSENT` et `REFERENCE_NON_ALPHATISABLE` distinguent
une fiche manquante d'un refus explicite d'alphatisation. Le détail indique
la référence, les preuves et les contrôles. Voir les
[critères d'identification](docs/referentiel-technique.md#unknown-références-et-compteurs-caméra).

Dans l'onglet `References`, saisir un CIP, un barcode, un nom ou un identifiant
(`idB:102`, `IdA:201`). Chaque boite conserve sa propre ligne, meme si plusieurs
boites partagent le meme CIP. Cliquer sur une ligne pour rejoindre son premier
passage ; `Enter` ouvre le premier resultat filtre.

Dans le viewer principal, cliquer sur la loupe a cote de `Masquer details`
pour afficher la recherche, masquee au demarrage. La loupe ou `Echap` dans le
champ la masque sans effacer la saisie ni les resultats.
Dans la trace brute, le champ `CIP / texte` retrouve les occurrences d'un CIP,
d'une heure ou de tout autre texte. Les boutons `<` / `>` et les touches
`Enter`, `F3` / `Shift-F3` dans le champ permettent de passer entre les
occurrences et de synchroniser le viewer. La trace brute est entierement
chargee avant l'ouverture du viewer depuis l'accueil.

## Controles automatiques

Depuis la racine du depot :

```powershell
python TraceAlphaViewer\Tools\validate_all.py
```

Cette commande lance les controles metier existants et les regressions du
viewer : identite des boites, recherche CIP, fermeture des vues et comparaison
du rendu canvas avec un dessin complet. Les controles qui dependent d'une
trace locale absente indiquent explicitement qu'ils sont ignores.

## Mesurer l'ouverture des grosses traces

Le benchmark conserve la precision complete et mesure separement le parsing,
les evenements, les diagnostics, les references, la preparation de la vue et
l'insertion de toute la trace brute. La fenetre est masquee par defaut ; ajouter
`--show` pour la rendre visible. Il ne cree aucun cache de trace.

```powershell
python TraceAlphaViewer\Tools\benchmark_loading.py TraceAlphaViewer\TracAlpha1_monistrol.txt
```

Pour comparer avec un commit anterieur, remplacer `REVISION_AVANT` par son
identifiant Git et executer ces commandes separement, sans autre traitement lourd :

```powershell
python TraceAlphaViewer\Tools\benchmark_loading.py TraceAlphaViewer\TracAlpha1_monistrol.txt --revision REVISION_AVANT --results-json TraceAlphaViewer\Tools\__pycache__\avant.json
python TraceAlphaViewer\Tools\benchmark_loading.py TraceAlphaViewer\TracAlpha1_monistrol.txt --compare-results TraceAlphaViewer\Tools\__pycache__\avant.json
```

La version Git des modules concernes est chargee en memoire, sans modifier
le depot. La comparaison verifie tous les champs et l'ordre des diagnostics et
references, ainsi que les nombres de frames, evenements et lignes. Le JSON
contient des donnees de diagnostic de la trace : il reste local et ne doit pas
etre versionne. Les temps incluent l'ouverture complete, sans profileur.

Pour isoler l'etape diagnostic sans Tk, `benchmark_diagnostics.py` mesure chaque
famille, les references, le stockage et le pic memoire. `--baseline-dir` charge
une copie locale des six modules `diagnostic`, `c2_analysis`, `c5_analysis`,
`trace_calendar`, `trace_observations` et `robot_drain`, sans toucher au depot.

```powershell
python TraceAlphaViewer\Tools\benchmark_diagnostics.py C:\Traces\Monistrol.txt --full --results-json TraceAlphaViewer\.trace_work\avant.json
python TraceAlphaViewer\Tools\benchmark_diagnostics.py C:\Traces\Monistrol.txt --full --compare-results TraceAlphaViewer\.trace_work\avant.json --results-json TraceAlphaViewer\.trace_work\apres.json
```

La comparaison exige les memes incidents complets, mesures, cameras, evenements,
references, index de navigation et metadonnees. Le total de cet outil couvre le
worker metier ; `benchmark_loading.py --ui-latency` mesure aussi l'affichage reel.
Les JSON contiennent des preuves terrain et restent strictement locaux.

Mesures locales du 26 octobre 2026 pour l'optimisation des diagnostics, en
precision trace, sans profileur et sans analyse concurrente :

| Trace | Diagnostics avant | Apres | Acceleration |
| --- | ---: | ---: | ---: |
| Monistrol | 65,2 s | 34,2 s | x1,91 |
| Astier | 78,8 s | 41,0 s | x1,92 |
| Atout Sud | 37,6 s | 22,2 s | x1,69 |

Tous les resultats compares sont identiques ; le pic memoire varie de moins de
0,4 %. L'ouverture reelle de Monistrol depuis l'accueil, texte brut compris,
passe de 127,7 a 100,0 s ; l'interface reste reactive. La navigation, la recherche
CIP et la lecture sont controlees hors mesure.
Ces temps sont indicatifs et dependent de la machine et de la trace. Lors de
cette premiere passe, le parser restait inchange. Les analyses partagent la chronologie et les faits textuels du
segment, sans cache de reouverture ni raccordement entre fichiers.

La passe suivante traite les frames au fil de la lecture : un collecteur commun
prepare evenements, mesures, references et lignes diagnostiques, puis les
snapshots independants sont ecrits par blocs de 500. Le chargement ne conserve
plus toute la liste des frames en memoire. `parse_file` reste disponible pour
les usages demandant une liste, avec les memes parametres et resultats.

La barre affiche une progression globale estimee. Les cinq etapes couvrent la
lecture/construction, les diagnostics, la finalisation des references, la
preparation du viewer et l'insertion du texte brut. Le viewer apparait lorsque
les analyses, les premieres pages et toute la trace brute sont pretes ; 100 %
est reserve a cet instant. Les phases avancees sont mesurees en travail realise,
sans animation fondant le pourcentage sur le temps ecoule.

Pour mesurer le worker complet et son pic memoire, puis comparer tous les champs
des frames et les artefacts metier hors chronometre, utiliser une copie locale
figee de l'etat precedent (repertoires `Models` et `Parser` compris) :

```powershell
python TraceAlphaViewer\Tools\benchmark_streaming_loading.py C:\Traces\Monistrol.txt --source-tree C:\Sources\Reference --results-json TraceAlphaViewer\.trace_work\flux-avant.json
python TraceAlphaViewer\Tools\benchmark_streaming_loading.py C:\Traces\Monistrol.txt --compare-results TraceAlphaViewer\.trace_work\flux-avant.json --results-json TraceAlphaViewer\.trace_work\flux-apres.json
```

Ces JSON et les copies de sources de reference restent locaux. Le benchmark
ne charge ni Tk ni les vues ; completer avec la mesure depuis l'accueil pour
inclure l'affichage et verifier la reactivite.

Mesures de cette seconde passe, le 26 octobre 2026, avec comparaison aux sources
locales deja optimisees ci-dessus. L'ouverture complete inclut le texte brut ;
le pic memoire porte sur le worker metier, avant le calcul des empreintes :

| Trace | Ouverture avant | Apres | Gain de temps | Pic worker avant / apres |
| --- | ---: | ---: | ---: | ---: |
| Monistrol | 99,0 s | 86,5 s | 12,6 % | 7 407 / 760 Mio |
| Astier | 102,3 s | 90,9 s | 11,1 % | 5 110 / 753 Mio |
| Atout Sud | 54,8 s | 50,3 s | 8,2 % | 2 413 / 415 Mio |

Toutes les frames et tous les artefacts compares sont identiques. Le gain de
temps reste sous la cible de 20 % ; la memoire du worker est divisee par 5,8 a
9,7. Le percentile 95 UI reste sous 17 ms et la pause maximale sous 267 ms.
Les poids de progression utilisent la mediane des parts mesurees sur ces trois
ouvertures, sans cache de trace. Les scenarios dossier conservent leurs limites
de fichiers et leurs deux sous-workers, dont les files sont drainees ensemble.

Les recherches de contexte diagnostic parcourent seulement la fenetre de lignes
utile. Les boites sans identite ne creent pas de fiches temporaires. Le texte brut
est insere par blocs en conservant les tags et la navigation ; les callbacks
entre blocs laissent l'interface traiter les autres actions.

Pour une trace seule, l'accueil peut preparer le texte brut pendant les calculs
si les ressources disponibles sont suffisantes. Le viewer reprend le meme
tampon Tk, sans recopier ses lignes ni relire le fichier. L'affichage attend
toujours les analyses, les premieres pages et le texte complet. Sur un poste
moins equipe, la preparation reste sequentielle. La fermeture ou une erreur
annule aussi cette preparation temporaire.

La nouvelle passe combine les calculs compiles depuis les memes sources Python,
les decodages textuels bornes au fichier, les copies independantes des snapshots,
la repartition des diagnostics, la projection diagnostique transmise par blocs
et la reutilisation de la base horaire consecutive du parser. La reference est
une copie figee des sources locales avant cette intervention, incluant les
modifications deja presentes. Mesures sans profileur ni cache applicatif de
trace, depuis l'accueil jusqu'au viewer entierement pret :

| Trace | Ouverture avant | Apres | Temps en moins | Repetitions par version |
| --- | ---: | ---: | ---: | ---: |
| Monistrol | 103,8 s | 39,2 s | 62,2 % | 3 (medianes) |
| Marche | 65,6 s | 31,4 s | 52,1 % | 1 |

Les trois ouvertures Monistrol conservent un percentile 95 UI sous 18,8 ms et
une pause maximale de 486,5 ms. La preparation anticipee du texte etait active
dans ces essais ; son activation depend de la memoire disponible. Ces mesures
qualifient ce poste et ces traces, sans promettre le meme gain sur chaque
fichier ou avec moins de ressources.

Mesures locales du 8 octobre 2026, sans profileur et sans cache applicatif,
jusqu'a la fin du chargement du texte brut :

| Trace | Avant | Apres | Acceleration |
| --- | ---: | ---: | ---: |
| Monistrol | 242,4 s | 69,8 s | x3,47 |
| Marche | 125,8 s | 42,8 s | x2,94 |
| Domineuc | 4,2 s | 3,3 s | x1,27 |

Les diagnostics et references ont ete compares integralement et sont identiques
sur les trois traces. Ces durees correspondent a la machine de validation.

Pour comparer un dossier sans perdre les modifications locales preexistantes,
conserver une copie des sources et des resultats dans `build` :

```powershell
python TraceAlphaViewer\Tools\benchmark_group_pipeline.py C:\Traces\Dossier --output build\dossier-avant --snapshot --filters
python TraceAlphaViewer\Tools\benchmark_group_pipeline.py C:\Traces\Dossier --output build\dossier-apres --compare build\dossier-avant --reuse-filter-checks
```

La comparaison relit toutes les frames et verifie les evenements, diagnostics,
references, mesures et cameras. Les six filtres deja controles sont reutilises
seulement si toutes les frames, evenements et le code de leur moteur sont
identiques ; sinon employer `--filters`. `benchmark_group_view.py` mesure
separement la preparation masquee des panneaux depuis ces resultats.
Pour une trace seule, `benchmark_loading.py --source-tree <copie-des-sources>`
permet d'utiliser cette reference locale a la place d'une revision Git.

## Garder la fenetre reactive pendant le chargement

L'accueil affiche les étapes du chargement et l'utilisation CPU/RAM. La frise
utilise Pillow pour le lissage, avec un dessin Tk si Pillow est absent. Installer
Pillow dans le même environnement Python que le viewer pour activer le lissage.

```powershell
python -m pip install pillow
```

Le [budget automatique](docs/referentiel-technique.md#processus-de-chargement-ressources-et-préparation-de-la-vue)
règle le parallélisme selon les ressources disponibles.

Qualification locale du 26 octobre 2026, Python 3.13, PC de 16 processeurs
logiques et 31,1 Gio de RAM : trois ouvertures completes par configuration,
sans profileur. Le pic ci-dessous est la mediane des pics de memoire cumulee
des processus mesures pendant le chargement, pas seulement du worker principal.

| Trace | Mediane precedente | Automatique | Gain | Pic cumule avant / apres |
| --- | ---: | ---: | ---: | ---: |
| Monistrol | 96,0 s | 82,4 s | 14,1 % | 1 091 / 2 697 Mio |
| Astier | 97,6 s | 77,4 s | 20,7 % | 1 284 / 2 653 Mio |
| Atout Sud | 50,3 s | 41,5 s | 17,3 % | 715 / 1 451 Mio |

Le groupe Lahlou (quatre segments valides) passe de 9,41 a 8,34 s en mediane
sur l'ouverture complete, soit 11,4 %. Son worker seul passe de 8,06 a 6,84 s.
La mediane des pics cumules pendant l'ouverture passe de 225 a 327 Mio.
Le profil dossier a quatre segments est retenu ; a trois places disponibles,
le logiciel conserve le profil precedent a deux segments.

Les trois cas conservent integralement leurs resultats. Le percentile 95 UI
reste sous 18 ms et la pause maximale sous 291 ms. Le profil trace seule
qualifie concerne les fichiers d'au moins 64 Mio, avec assez de CPU et de budget
pour quatre calculs. Les profils a deux ou trois calculs restent sequentiels.
Ces mesures illustrent un compromis temps/memoire, sans garantir le meme gain
sur un autre PC.

Sur un parcours de 200 retours repartis entre vingt blocs, Astier passe de
1,52 a 0,45 s avec 58 Mio de cache supplementaire ; Atout Sud de 1,73 a 0,57 s
avec 75 Mio. Les lectures de blocs passent de 200 a 20, les autres acces sont
servis par le cache. Ces mesures de navigation sont distinctes du chargement.

`Tools/qualify_auto_resources.py <dossier-traces> --baseline <sources-figees>
--output <dossier-local>` repete les ouvertures de Monistrol, Astier, Atout Sud
et du groupe Alpha 031 de Lahlou. `--reuse` est reserve aux controles acquis
dont les sources sont restees inchangees. Les mesures et les copies de reference
restent locales ; aucun profil n'est active automatiquement par cet outil.

L'ouverture attend la préparation des analyses, des premières pages et de la
trace brute. Les sessions utilisent un stockage temporaire et sont nettoyées à
la fermeture. Voir le [stockage des frames](docs/referentiel-technique.md#chargement-par-segment-et-framestore).

Pour mesurer une ouverture reelle avec deplacements, redimensionnements et
reductions de la fenetre :

```powershell
python TraceAlphaViewer\Tools\benchmark_loading.py TraceAlphaViewer\TracAlpha1_monistrol.txt --ui-latency --exercise-window --require-responsive --timeout 180 --results-json TraceAlphaViewer\Tools\__pycache__\monistrol_reactif.json
```

Executer les deux grosses traces separement, sans profileur ni autre traitement
lourd. `--require-responsive` exige un percentile 95 sous 100 ms et aucun
intervalle superieur ou egal a 500 ms. `--compare-results` verifie les analyses
contre l'export precedent. Ajouter `--verify-frames --verify-analyses` pour
comparer tous les champs des frames et evenements au parser direct, les six
filtres metier et le rapport complet (hors date de generation). Ces comparaisons
ont lieu apres la mesure, une fois la fenetre fermee. `--check-navigation`
controle la recherche CIP, la synchronisation des frames et le player ;
`--screenshot` permet une capture locale du viewer.

Mesures locales du 9 octobre 2026, depuis l'accueil jusqu'a la fin du texte brut :

| Trace | Ouverture initiale | Chargement reactif | Gain | Percentile 95 | Pause maximale |
| --- | ---: | ---: | ---: | ---: | ---: |
| Monistrol | 242,4 s | 82,1 s | x2,95 | 20,7 ms | 230,2 ms |
| Marche | 125,8 s | 55,3 s | x2,28 | 20,2 ms | 149,4 ms |

Apres ajout des bilans de mesure, controles en arriere-plan le 9 octobre 2026 :
Monistrol 79,4 s (p95 16,5 ms, maximum 215 ms), Marche 55,3 s
(p95 16,4 ms, maximum 210,2 ms). Les benchmarks n'ouvrent plus de fenetre
visible par defaut. Les controles de disposition 1920 x 1080 ont ete valides
separement aux echelles d'interface 100 %, 125 % et 150 %.

Domineuc charge tout son texte en 4,7 s (pause maximale 131,3 ms), avec les mêmes
diagnostics et références et une navigation validée. Sur une petite trace, le
lancement du processus et le stockage temporaire ajoutent un coût fixe.

Les frames, evenements, diagnostics, references, filtres et rapports ont ete
compares integralement sur les deux traces. `validate_reactive_loading.py`,
inclus dans `validate_all.py`, controle aussi les lectures aleatoires, les
limites des blocs, le cache, les erreurs de stockage/worker, les annulations,
le nettoyage, les vues de retour et le viewer de dossier.

## Rapport : UNKNOWN, series et navigation

Le compteur UNKNOWN présente les boîtes qui restent inconnues après CB1 et CB2
sur les passages Alpha. En Alpha seul, il figure dans le **Bilan des passages**.
Avec des sources Oméga, il figure sous **Lecture des caméras**. Les couleurs du
compteur sont vert sous 8 %, jaune de 8 à 12 % inclus, rouge au-delà et neutre
si le taux est indisponible.

Les cartes CB1 et CB2 partagent le total des passages décodés. Les observations
**Plusieurs codes lus sur CB1** et **Disparition de C4** ouvrent les preuves de
la tentative concernée.

Les **priorités** et le **radar** résument les anomalies. La liste **Tous les
diagnostics** donne accès aux détails, aux séries et aux lignes sources. Le
bilan des vidages T5 garde les jours sans demande. Les orientations probables
sont consultables par référence. Voir les
[règles de calcul](docs/referentiel-technique.md#diagnostics-terrain) et la
[présentation web et PDF](docs/referentiel-technique.md#livraison-des-rapports).

Après un `git pull` qui touche le rapport, reconstruire `report_app` avec
`npm.cmd run build` sous Windows. Relancer le viewer et générer un rapport pour
appliquer les changements.

Le benchmark `TraceAlphaViewer/Tools/benchmark_report.py` mesure duree, taille
HTML/JSON et lectures de blocs, trois fois sur la meme session :

```powershell
python TraceAlphaViewer\Tools\benchmark_report.py --session build\benchmark-rapport --prepare chemin\trace.old --label avant
python TraceAlphaViewer\Tools\benchmark_report.py --session build\benchmark-rapport --refresh-camera --label apres
```

Les sessions et resultats restent locaux dans `build/` ; `--revision` permet une
comparaison Git. La preparation de la session est hors du temps de generation.

Comparatif local du 15 octobre 2026 face a `db8e292`, mediane de trois generations,
sur les memes sessions et sans autre traitement lourd :

| Trace | Avant | Apres | Gain | Blocs lus avant / apres | HTML avant / apres |
| --- | ---: | ---: | ---: | ---: | ---: |
| Monistrol | 49,4 s | 6,9 s | x7,2 | 3 367 / 612 | 31,0 / 8,3 Mo |
| TracAlpha1_017 | 12,5 s | 3,6 s | x3,5 | 891 / 398 | 6,9 / 7,4 Mo |

Les compteurs restent identiques. Les liens de preuves ajoutent des donnees au
rapport 017, moins repetitif ; le gain de temps provient surtout des lectures
ciblees. Ces mesures concernent la generation, pas le temps d'ouverture du
navigateur ni la lecture initiale de la trace.

## Fichiers importants

- `TraceAlphaViewer/Main.py` : point d'entree de l'application
- `TraceAlphaViewer/Views/traceView.py` : viewer principal et controles
- `TraceAlphaViewer/Widgets/machine_canvas.py` : dessin machine et logique de placement
- `TraceAlphaViewer/Parser/trace_parser.py` : parser et cycle des boites
- `TraceAlphaViewer/Models/reference_index.py` : index references/boites
- `TraceAlphaViewer/Widgets/reference_panel.py` : onglet References
- [Consignes de contribution](AGENTS.md)

## Notes

- Le projet est centre sur l'inspection locale des traces Alpha.
- La position metier T5 utilise le `x_pos` trace, pas l'encodeur moteur `pT5`.
- Les décisions parser et rendu figurent dans le [référentiel technique](docs/referentiel-technique.md).
