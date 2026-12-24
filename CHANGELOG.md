# Journal des interventions

## 2026-12-24 — Suite des boîtes déposées en zone de retour Alpha

Le rapport affichait « Pas de suite retrouvée » pour 503 dépôts sur 690 à Lafayette Centrale. La longueur des traces n’était pas en cause : la suite dépendait du seul numéro de série lu par les caméras, absent de 449 de ces boîtes.

- Suites certaines : le numéro de série suffit désormais sans limite de 30 minutes après le dépôt, ni de 5 minutes entre la caméra et T5. La fiche envoyée au robot sert de repli.
- Suites probables : sans numéro de série, une boîte est reconnue à ses dimensions, son poids, son produit et son lot si elle est seule à correspondre dans les 30 minutes. Elles restent séparées des suites certaines, avec les mesures avant et après.
- Suites non établies : la raison remplace « Pas de suite retrouvée ».
- Le parcours d’une boîte s’affiche sur la bonne ligne quand plusieurs traces Alpha sont réunies.

À Lafayette Centrale : 225 suites certaines (187 avant), 134 probables et 331 non établies.

Contrôles réussis : règle des suites probables notée sur neuf récupérations en masquant les numéros de série connus, 1 628 réponses justes sur 1 704 (96,5 % avec balance, 93,4 % sans) ; les 70 validateurs applicables, dont cinq nouveaux tests dans `validate_omega_analysis` ; rapport réel identique hors suites, généré en 13 secondes comme avant ; panneau relu hors écran à 1 860 et 390 px. EXE reconstruit (2026.12.24.1403) et validé par `validate_exe.py`.

## 2026-12-24 — Rapport web généré trois fois plus vite

Sur une récupération avec une trace Alpha de 85 Mo, quatorze traces Oméga (188 Mo) et la base, la génération passe de 41 à 13 secondes environ, sans changement de contenu :

- l’horodatage n’est relu que lorsque la seconde change ;
- les expressions coûteuses de l’analyse Oméga et des essais CB1 ne s’exécutent que si un mot obligatoire est présent ;
- les preuves sont lues sans reconstruire toutes les frames de leur bloc ;
- le rapport est encodé une seule fois, et son JSON n’est plus indenté ;
- la base de l’Alpha est lue pendant l’analyse Oméga ;
- cinq modules de lecture du rapport rejoignent le lot Cython ;
- à partir de 16 Mo de traces Oméga, jusqu’à deux processus auxiliaires aident à les lire. Le rapport occupe alors trois des quatre places communes : une trace ouverte au même moment peut se charger plus lentement.

Contrôles réussis : résultats identiques avant et après sur 343 traces (horodatage), 29 traces avec Oméga, 12 avec base et 32 traces Alpha seules, rapport complet identique hors date de génération ; les 70 validateurs applicables, dont quatre nouveaux tests dans `validate_report_preparation`. EXE reconstruit (2026.12.24.1322) et validé par `validate_exe.py` : le même rapport passe de 41 à 13 secondes avec lui.

## 2026-12-24 — Suivi Oméga plus lisible

Le volet ouvert depuis l’anneau « Prise par Oméga » est refait. Il empilait des cadres sans dire de quelle boîte il s’agissait et affichait dix prises sous un compteur de 76 sans le signaler. L’anneau est inchangé.

Chaque destination s’ouvre sur un titre chiffré, une répartition et un tableau d’une ligne par prise. Rangements : étagère ou goulotte, et emplacement. Zone de retour Alpha : motif relevé par l’Alpha, produit, dimensions et suite de la boîte. Destination à vérifier : dernière action connue. Un clic sur la répartition filtre la liste. Une ligne s’ouvre sur le déroulé en clair, avec les lignes brutes et leurs numéros. « Parcours après retour » rejoint le détail de la boîte concernée. « Autres rangements confirmés » devient « Goulottes, ajout au stock », aussi dans le PDF, ces rangements venant tous de l’ajout en goulotte. Les calculs et les effectifs sont inchangés.

Contrôles réussis : `validate_omega_analysis` (32 tests), `validate_report_browser` (21), `validate_health_radar` (15), `validate_robot_box_counts` (13) et `validate_cb1_scenarios` (10), `node --check` et `npm run build`. Anneau comparé avant et après sur deux rapports réels : HTML et image identiques. Volet relu hors écran sur trois rapports réels, de 390 à 1 900 px. Inclus dans l’EXE 2026.12.24.1322.

## 2026-12-23 — Boîtes en boucle et refus de dimensions

Nouvelle alerte « Boîtes qui tournent en boucle » : la même boîte, reconnue à son numéro de série, repasse au moins cinq fois sur T5. Le rapport donne le produit, le nombre de passages, le motif, le numéro de série et la part de tous les passages sur T5. Elle devient critique à partir de 50 passages et d’un passage sur dix.

« Boîtes refusées, dimensions incohérentes » se lit maintenant dans la trace seule. Elle sépare les boîtes probablement sur la tranche des mesures différentes de la fiche, compte les boîtes distinctes et cite les fiches à vérifier. « Boîtes dans le mauvais sens » y renvoie.

Avec la base : nombre de boîtes refusées en boucle par jour, et absence de réponse de CB2 (code 24) réunie à « Lecteur de codes sans réponse ».

Contrôles réussis : les 70 validateurs applicables, dont `validate_alpha_messages` (15 tests) et `validate_alpha_database` (17 tests) ; règles mesurées sur 187 traces ; rapport web d’une trace réelle avec base relu hors écran à 1 360 et 390 px. EXE 2026.12.23.1730 construit et validé.

## 2026-12-23 — Boîtes perdues sur T3

Nouvelle alerte « Boîtes perdues sur T3 » : C5 ne voit pas la boîte, l’Alpha oublie son identité, puis la recrée en inconnue d’après la balance. Le rapport indique combien avaient déjà un produit identifié et, si la balance était vide et le poids concordant, leur produit d’origine probable avec poids et dimensions.

Avec la base, ces boîtes ne sont plus comptées comme non lues par CB1 et CB2 : la carte des caméras les donne à part, et « Lectures jour par jour » montre leur évolution.

Contrôles réussis : les 70 validateurs applicables, dont `validate_alpha_messages` (10 tests) et `validate_alpha_database` (15 tests) ; règle d’origine mesurée sur 206 traces ; rapport web d’une trace réelle avec base relu hors écran à 1 360 et 390 px. EXE 2026.12.23.1730 construit et validé.

## 2026-12-22 — Diagnostic appuyé par la base de l’Alpha

Lecture facultative d’une copie de `BASEALPHA*.MDB`, posée à côté de la trace ou reçue dans le ZIP de MekaGyver. Elle complète le rapport des traces ouvertes, sur leur période, sans section à part :

- les erreurs de la base rejoignent les scénarios existants, ou créent celui qui manque ;
- les erreurs en hausse un jour donné sont signalées en tête, avec un accès au scénario ;
- la carte « Lecture des caméras » montre les lectures par caméra et une caméra devenue muette ;
- `TypeCodeLuAutorise` de CB1 et CB2 est contrôlé (1 attendu) ;
- les jours de lecture forment un graphique en bas du rapport.

Nouveaux scénarios tirés de la trace seule : boîtes refusées par le HOST avec leur destination, lecteur sans réponse, boîtes absentes à la butée ou trop proches sur T5, balance T3 chargée, poubelle pleine. Le motif « trop proche » remplace « à préciser » lorsqu’il est écrit dans la trace. Les lignes sont rattachées par numéro et heure, jamais par le seul CIP. La base d’origine est copiée, jamais ouverte.

Contrôles réussis : les 70 validateurs applicables avec le lot Cython recompilé, dont `validate_alpha_database` (14 tests) et `validate_alpha_messages` (5 tests) ; rapports web et PDF relus hors écran sur une trace, une trace avec Oméga et un lot de cinq, avec et sans base ; ZIP à deux Alpha extrait, regroupé et relié à sa base. EXE non reconstruit.

## 2026-12-21 — Mise à jour depuis le SAV

L’exécutable porte sa version (date de compilation `AAAA.MM.JJ.HHMM`, écrite par `Tools/build_exe.py` dans `_build_version.py` et `dist/TraceAlphaViewer.version`), affichée en bas de l’accueil. Au lancement, `Models/self_update.py` lit `https://sav.mekapharm.fr/mekagyver/tracealphaviewer/version.json`, vérifie sa signature RSA SHA-256 avec la clé de publication de MekaGyver (`Models/update_key.py`) et propose « Mettre à jour » dans le pied de l’accueil. Après confirmation, l’exe est téléchargé dans `%LOCALAPPDATA%\TraceAlphaViewer\mise-a-jour`, contrôlé (taille, SHA-256), puis il remplace l’ancien au même chemin et le relance. La publication est faite par « Générer et publier » de MekaGyver.

Contrôles réussis : signature réelle vérifiée et altération refusée, téléchargement et installation simulés, `validate_trace_inbox`, `validate_trace_intake_ui`, `validate_auto_resources_ui`, démarrage `--validate-startup`, rendu du bouton relu. Mise à jour réelle non essayée. EXE non reconstruit.

## 2026-12-21 — Jours repliables et nettoyage du serveur SAV

Chaque jour du tableau « Traces reçues du SAV » se replie d’un clic sur sa date ; les jours passés sont repliés par défaut, seul aujourd’hui reste ouvert. La barre de défilement ne fait plus osciller le tableau quand la liste est courte. Replié, il indique le nombre d’envois et ses nouvelles. À chaque relevé, les envois de plus de 7 jours sont supprimés du serveur FTPS, récupérés ou non. Le statut indique le nombre de suppressions, ou le refus du serveur, avec un nouvel essai une heure plus tard. Les copies du Bureau ne sont pas touchées.

Contrôles réussis : `validate_trace_inbox` étendu au nettoyage simulé, compilation des modules touchés, contrôle du panneau avec envois fictifs (repli, compteur, clavier, suppression, échec puis attente) et rendu relu à 100 %. Suppression réelle sur le serveur non essayée. EXE non reconstruit.

## 2026-12-19 — Tableau des traces reçues du SAV

Le tableau de l’accueil passe de deux lignes visibles à toute la hauteur disponible. Les envois sont groupés par jour, avec pharmacie, trace et période couverte, heure, taille et état. Ajout d’une recherche, d’un filtre « Nouvelles », du compteur de nouveautés, de l’heure du dernier relevé et de la navigation au clavier. L’en-tête de l’accueil est resserré. Le relevé et le téléchargement sont inchangés.

Contrôles réussis : `validate_trace_intake_ui`, remis à jour après le retrait du bouton de collage et étendu au tableau, `validate_auto_resources_ui`, `validate_trace_inbox`, `validate_trace_intake`, `validate_viewer_theme`, `validate_alpha_folder_ui` et `validate_reactive_loading`. Rendu relu à 100 et 150 % avec des envois fictifs. EXE reconstruit.

## 2026-12-02 — Alignement des cartes et compteurs Alpha/Oméga

La carte « À vérifier en premier » et la carte « Lecture des caméras » s’étirent à la même hauteur lorsqu’elles sont côte à côte. Le compteur caméra compact affiche le ratio avec une barre oblique et son pourcentage dans l’en-tête, juste après le triangle lorsqu’il est présent. « Rangé » revient à gauche de « Rejet » avec les mêmes dénominateurs. L’anneau garde le libellé « Rangements confirmés ».

`node --check public/report-ui.js`, `npm.cmd run build`, `python -B TraceAlphaViewer/Tools/validate_omega_analysis.py -q` (27 tests) et `git diff --check` réussissent. Vérification du rapport mixte de Delapeupleraie à 1 891, 1 360 et 390 px, avec comparaison des hauteurs sur ordinateur, valeurs de la capture, position du compteur et clic vers le détail des rangements. EXE non reconstruit.

## 2026-12-02 — Récupérations Alpha et Oméga conservées par pharmacie et date

Les ZIP/RAR ouverts depuis l’accueil étaient extraits pour la durée du viewer. Après validation, les fichiers extraits sont maintenant publiés ensemble dans `Bureau/trace alpha/<pharmacie>/AAAA-MM-JJ/Recuperation_NNN` selon la date locale d’import. Le collage d’une trace Alpha seule suit la même organisation. Les noms et les sous-dossiers sont conservés et les récupérations du même jour sont numérotées sans remplacement. Un fichier déjà récupéré se rouvre en place. La découverte d’Oméga reste limitée à la récupération correspondante. Une archive déclarant plusieurs pharmacies est refusée avant publication. Les fichiers sources et les dossiers déjà classés restent à leur emplacement.

Vérifications réussies avec `python -B TraceAlphaViewer/Tools/<script>.py` pour `validate_trace_intake -q` (20 tests, avec ZIP, RAR4, objet virtuel OLE, conflits, mêmes noms et dates différentes), `validate_trace_intake_ui` (Bureau privé), `validate_folder_catalog -q` (4), `validate_folder_groups -q` (14) et `validate_omega_analysis -q` (27). La compilation Python avec `compile()` et `git diff --check` réussissent. Les tests emploient des archives fictives et des destinations temporaires. TeamViewer réel non testé. EXE non reconstruit.

## 2026-12-02 — Présentation des prises Oméga et actions suivantes

Le rapport mixte comparait visuellement les rangements aux passages dans le même bandeau. Le compteur UNKNOWN est déplacé dans « Lecture des caméras ». Le bandeau conserve Rejet et le radar reçoit le même ratio, avec le détail des refus, suppressions, évacuations et suites à vérifier. L’anneau « Prise par Oméga » présente les issues des prises enregistrées côté Alpha. Le clic sur l’IdA prépare un rejeu deux secondes avant la prise dans le même segment. La preuve exacte reste accessible séparément.

Le détail « Destination à vérifier » ventile les prises par action attribuable, avec preuves bornées pour PUTE, PUTA, EMPTY, les erreurs de déplacement et les autres actions. Les commandes voisines et les copies contradictoires sont présentées comme contexte sans confirmer une destination. Le rapprochement et les critères de confirmation existants restent en place. Le PDF reprend les effectifs.

Vérifications réussies avec `python -B TraceAlphaViewer/Tools/<script>.py -q` pour `validate_omega_analysis` (27 tests), `validate_report_browser` (21) et `validate_health_radar` (15). Les contrôles couvrent les commandes et réponses, les copies contradictoires, la fin de trace, le recul par segment et les clics du rapport vers le bridge. `node --check public/report-ui.js`, `npm.cmd run build`, la compilation Python avec `compile()` et `git diff --check` réussissent. Suite générale non relancée. EXE non reconstruit.

Le rapport enregistré de Réhel a été rejoué dans Edge à 1 440 et 390 px, avec contrôle du PDF. Il affiche 72 UNKNOWN et 746 rejets sur 3 700 passages, et 1 298 rangements sur 2 954 prises. Les journaux Oméga d’origine n’ont pas été retrouvés dans les emplacements accessibles consultés. La première prise IdA 92012 et les neuf autres exemples enregistrés s’arrêtent au GET acquitté. Les 1 056 destinations restent à rejouer avec les journaux bruts pour établir leur répartition réelle.

## 2026-12-02 — Familles des références techniques ou absentes sur T5

Le rapport regroupait les références techniques sous un seul motif et n’en conservait que dix exemples. Le bilan Web présente désormais les familles repliables avec leurs effectifs complets et jusqu’à dix exemples récents navigables. Les codes comme `ALPHA-DET-195[HDim]` sont classés par le motif entre crochets. Le PDF reprend les effectifs. Les rapports sans ces données gardent leur liste plate. Les règles d’exclusion et le traitement Oméga sont conservés.

Rejeu en lecture seule via le worker et le stockage du viewer, avec comparaison aux calculs compilés antérieurs. Yahyaoui conserve 741 passages, 464 boîtes non comparées et 249 exclusions du motif dans les deux rejeux, réparties en 197 inconnues, 22 autres codes, 18 LZ et 12 HDIM. Le rapport enregistré antérieurement affichait 231 pour ce motif, tandis que le rejeu de référence effectué juste avant ce changement en compte déjà 249. L’Alpha 2 vérifié conserve 283 passages, 96 exclusions et 29 références techniques. Les deux rapports ont été ouverts dans Edge en arrière-plan avec vérification de chaque effectif et des identifiants de preuve.

Vérifications réussies avec `python -B TraceAlphaViewer/Tools/<script>.py` pour `validate_measurement_report -q` (41 tests), `validate_folder_groups -q` (14), `validate_report_browser -q` (21), `build_acceleration` et `build_acceleration --check`. Le nouveau test navigateur a été rejoué en Python et Cython, avec la somme multi-segments, l’ouverture d’un exemple à sa ligne exacte, le PDF et l’ancien rendu. `node --check public/report-ui.js`, `npm.cmd run build`, la compilation Python avec `compile()` et `git diff --check` réussissent. Suite générale non relancée. EXE non reconstruit.

## 2026-12-02 — Identités T3 et T4 lors des transferts simultanés

Sur Alpha 1, l’arrivée du Doliprane sur T3 écrasait la boîte UNKNOWN encore en transit vers T4. Le parseur conserve désormais la boîte ciblée par la demande T3 → T4. L’arrivée sur C6 et l’idB de confirmation restent rattachés à cette boîte, tandis que le transfert depuis EA conserve la nouvelle boîte sur T3. Les demandes suivantes, les échecs explicites et le redémarrage bornent l’attente.

Rejeu réel en lecture seule avec le lot Cython précédent, le nouveau lot et Python. Dans le cas Alpha 1, C5 et C6 affichent respectivement le Doliprane et l’UNKNOWN, puis la création T5 conserve ALPHA-INC-198, IdA 794083, ligne 255803. Le calcul du bilan mixte avec ses ancrages Alpha confirme le même motif et la même ligne que le rapport d’origine. Sur deux fichiers dont la base déclarée est Alpha 2, 23 356 et 28 403 états ont été comparés. Les états T3/T4, les boîtes T5 et les codes, effectifs et bornes des diagnostics sont identiques avant et après. Python et Cython donnent les mêmes résultats sur les trois rejeux.

Les 12 diagnostics complets de chaque trace Alpha 2, preuves comprises, ont aussi été comparés et sont identiques avant et après. Vérifications réussies avec `python -B TraceAlphaViewer/Tools/<script>.py` pour `validate_parser_dispatch -q` (13 tests), `validate_streaming_parser -q` (9), `build_acceleration`, `build_acceleration --check` et `validate_native_acceleration -q` (7). Compilation Python avec `compile()` et `git diff --check` réussis.

`python -B TraceAlphaViewer/Tools/validate_all.py` reproduit les trois échecs déjà consignés dans `validate_camera_recovery.py`, `validate_priority_impact.py` et `validate_robot_box_counts.py`. Il a aussi révélé qu’une erreur affichée avant le premier chargement pouvait accéder à un attribut absent sur l’accueil. Le nettoyage des archives vérifie désormais que le chargement a démarré. `validate_auto_resources_ui.py` (4 tests) et `validate_trace_intake_ui.py` passent après cette correction. Suite générale non relancée après cette correction ciblée. EXE non reconstruit.

## 2026-12-02 — Identité pharmacie des traces Alpha de première génération

Le format `BASEALPHA1_<pharmacie>.MDB` échappait au motif de recherche et le classement exigeait une paire Alpha/BASEFIC. La déclaration d’ouverture de cette base renseigne désormais l’identité commune au classement, au catalogue et au rapport. Une trace contenant des déclarations contradictoires reste à vérifier. Les copies déjà classées restent à leur emplacement.

Vérifications réussies depuis la racine avec `python -B TraceAlphaViewer/Tools/<script>.py -q` pour `validate_trace_intake` (17 tests, dont le reclassement par collage OLE), `validate_folder_catalog` (4) et `validate_report_browser` (20, dont l’affichage web et PDF de l’identité). La compilation Python avec `compile()`, `node --check public/report-ui.js`, `npm.cmd run build` et `git diff --check` réussissent. EXE non reconstruit.

## 2026-12-02 — Collage des archives ZIP et RAR sur l’accueil

La réception refusait les archives et la recherche Oméga regardait uniquement le dossier voisin de la trace Alpha. L’accueil accepte désormais un ZIP ou un RAR par le bouton de collage, par Ctrl+V ou par dépôt. Le worker extrait les traces avec progression et annulation par Échap, ouvre directement une trace Alpha ou le catalogue s’il y en a plusieurs, puis rend les compagnons Oméga disponibles dans l’ensemble de l’arborescence extraite. Les preuves Oméga homonymes affichent leur chemin relatif. Les archives restent intactes et les extractions partielles sont retirées. Les vues conservées partagent leur extraction jusqu’à la fermeture du dernier viewer ou catalogue.

Vérifications exécutées depuis la racine avec `python -B TraceAlphaViewer/Tools/<script>.py` : `validate_trace_intake -q` (16 tests), `validate_trace_intake_ui` (bureau Windows privé, accueil 100/125/150 %, réception et annulation), `validate_omega_analysis -q` (24 tests) et `validate_report_preparation -q` (9 tests), toutes réussies. Les premiers contrôles ont corrigé un accès au résultat du catalogue et aligné la fixture sur les mêmes noms et décalages de lignes des sources. Compilation des sources avec `compile()` et `git diff --check` réussis. Les essais utilisent des objets OLE Windows et des archives fictives, dont du RAR4, sans écrire dans le presse-papiers de l’utilisateur. Le collage depuis l’Explorateur et TeamViewer n’a pas été essayé manuellement.

RAR validé avec la bibliothèque présente sur ce Windows. Le packaging accepte une bibliothèque autonome `archive.dll` fournie via `TRACE_ALPHA_LIBARCHIVE` pour couvrir les postes dépourvus de lecteur système. Ce chemin de packaging et RAR5 n’ont pas été validés sur un autre poste. EXE non reconstruit.

## 2026-12-01 — Scénarios CB1 au-dessus des passages

L’accordéon « UNKNOWN signalé par CB1 » affiche désormais les deux scénarios avant la liste des passages. L’aperçu Davasse a été actualisé. `node --check public/report-ui.js`, `npm.cmd run build` et `git diff --check` réussissent. `python -B TraceAlphaViewer/Tools/validate_cb1_scenarios.py -q` passe (10 tests), avec contrôle de l’ordre sur ordinateur et mobile. Le premier essai a montré qu’un test du mode mixte devait attendre l’affichage asynchrone de la preuve. EXE non reconstruit.

## 2026-12-01 — Scénarios CB1 dans l’anneau rouge

Le rapport insérait un bloc autonome de scénarios avant les diagnostics. « Disparition de C4 » et « Plusieurs codes lus sur CB1 » sont désormais rangés dans « Sans prise confirmée », puis « Suite à vérifier » et « UNKNOWN signalé par CB1 ». Le PDF les place dans le bilan sans prise. Les détections, compteurs de passages, pagination et liens de preuve sont conservés.

Edge en arrière-plan a vérifié le clic sur le secteur rouge de Davasse à 1 440 et 390 px à partir du rapport enregistré de 17 h 10. Les 82 passages sans prise, les 41 passages du motif CB1 et les 54 et 36 tentatives des deux listes sont conservés. Le premier rapport enregistré essayé était antérieur à l’ajout des scénarios. L’aperçu local a été actualisé avec le rapport correspondant à la capture.

`node --check public/report-ui.js` et `npm.cmd run build` dans le dossier du rapport réussissent. Les scripts exécutés avec `python -B TraceAlphaViewer/Tools/<script>.py -q` passent pour `validate_cb1_scenarios` (10 tests, avec PDF, pagination, navigation et repli pour un motif absent), `validate_omega_analysis` (23 tests) et `validate_report_browser` (19 tests). `git diff --check` réussit. L’aperçu autonome permet de consulter les preuves ; l’ouverture de la trace source a été vérifiée sur le rapport local avec le bridge de test. EXE non reconstruit.

## 2026-12-01 — Rapport web simplifié et zone T2/C4/T3 regroupée

La rubrique « Tous les diagnostics » affiche directement les zones à gauche et le détail sélectionné à droite. Le choix de présentation, la recherche et les filtres par niveau ou famille ont été retirés. Les intitulés T2/C4 et T3/C4 séparaient des incidents du même passage. La présentation réunit sous T2/C4/T3 le Cube Stop, le défaut de passage T3 -43, la boîte déjà sur C4 (-88), l’électroaimant T2, le temps C4 dépassé (-87) et C5 non atteint (-46). Le diagnostic propre au signal C5 conserve sa zone. Chaque diagnostic garde ses chiffres, ses preuves et ses raccourcis depuis les priorités.

Sur les données enregistrées de Davasse, Edge en arrière-plan a vérifié les 19 diagnostics en 7 zones, dont les 6 attendus sous T2/C4/T3, le défilement, le raccourci de priorité, la demande d’ouverture de la preuve à la ligne 143088 et le rendu à 1 440 et 390 px. L’aperçu autonome `build/Apercu-affichages-Davasse.html` a été actualisé.

`npm.cmd run build` dans le dossier du rapport, `node --check` et `git diff --check` réussissent. Les scripts exécutés avec `python -B TraceAlphaViewer/Tools/<script>.py -q` passent pour `validate_report_browser` (19 tests), `validate_non_alphatisable` (9 dont 1 ignoré), `validate_report_restoration` (7 dont 1 ignoré), `validate_c2_signal`, `validate_c3_signal`, `validate_c5_signal`, `validate_c5_axes_browser`, `validate_field_summary`, `validate_motor_dp`, `validate_t5_drive`, `validate_t5_robot_drain` et `validate_report_series` (6 après correction du sélecteur). `validate_robot_box_counts` reproduit le défaut de libellé déjà consigné pour le résumé du vidage T5. Suite générale non relancée. Le script de captures du manuel a été adapté et vérifié par compilation Python. EXE et manuel non régénérés.

## 2026-12-01 — Zones machine et détail côte à côte

À la demande de l’utilisateur, « Zones et détail » remplace « Liste et détail » dans le menu Affichage. La liste plate est regroupée selon les mêmes zones et le même ordre que « Par zone machine ». La colonne conserve son défilement lors d’un clic et met en évidence le diagnostic affiché. Les filtres recalculent la sélection visible et les raccourcis depuis les priorités montrent la cible. Sous 800 px, la liste passe au-dessus du détail.

Le rapport web a été reconstruit avec `npm.cmd run build`. La suite `python -B TraceAlphaViewer/Tools/validate_report_browser.py -q` passe avec 19 tests. Le contrôle Davasse dans Edge en arrière-plan vérifie les 19 diagnostics répartis en 10 zones, la sélection après défilement et après filtrage, le renvoi depuis une priorité, la demande de navigation à la ligne 143088 et le rendu à 1 440 et 390 px. L’aperçu autonome a été actualisé sous `build/Apercu-affichages-Davasse.html`. Les fichiers de trace et les rapports existants restent conservés. EXE non reconstruit.

## 2026-12-01 — Dix vues pour parcourir les diagnostics

La liste de Davasse séparait le titre et les chiffres sur toute la largeur, ce qui ralentissait la lecture. Le bouton « Affichage », à côté des filtres, permet d’essayer les dix nouvelles vues et de retrouver la liste d’origine. Tableau pour comparer les chiffres, fiches avec le premier contrôle, colonnes par gravité, regroupement par zone, dernières occurrences, liste avec détail, lecture unitaire, contrôle avec cases, matrice interactive et comparaison de deux diagnostics. Le choix reste dans le rapport ouvert. Les modes réutilisent les mêmes diagnostics, filtres et preuves. Les regroupements comptent les types de diagnostics et gardent les chiffres propres à chacun.

Le rapport Davasse existant a servi à produire l’aperçu autonome `build/Apercu-affichages-Davasse.html`. Les onze choix ont été ouverts dans Edge sans fenêtre visible, à 1 440 et 390 px, sur les 19 diagnostics. Aucun débordement horizontal ni erreur JavaScript. Captures des fiches, de la matrice et du détail côte à côte vérifiées. L’aperçu autonome utilise les données déjà enregistrées. Les liens qui positionnent le viewer nécessitent un rapport ouvert depuis le viewer actif.

Le test de navigateur couvre les dix vues, le retour à l’original, le tableau déroulant, la matrice, les deux sélections de comparaison, la liste de contrôle, le renvoi depuis une priorité et la conservation du filtre de recherche. Les premiers essais ont corrigé un contrôle manquant dans la fixture et les sélecteurs du test. `python -B TraceAlphaViewer/Tools/validate_report_browser.py -q` a réussi (19 tests), ainsi que le test ciblé seul, `npm.cmd run build` dans le dossier du rapport, `node --check` et `git diff --check`. Aucun rebuild de l’EXE. Le bouton est disponible dans les rapports générés avec cette version du viewer.

## 2026-12-01 — Lignes individuelles dans « Suite à vérifier »

Sur Davasse, un recul de 1,7 seconde coupait le bilan détaillé alors que le compteur caméra conservait la continuité. Le rapport comptait 69 passages sans création T5 associée, mais retrouvait 71 candidats et écartait leur liste. Le bilan conserve désormais l’ordre des lignes et tolère 2 secondes de recul depuis le maximum du segment. Les frontières de fichiers, les changements d’époque et les reculs supérieurs restent des coupures.

Les passages concordants ont un motif précis et un lien vers la ligne source. Les rejets multiples CB1 disposent des preuves de lecture et de rejet. Une fin de transfert T2→EA sépare les tentatives CB1 et ne suffit pas à conclure à une disparition de C4. En cas d’écart persistant, le rapport explique pourquoi il présente un effectif sans liste. Le PDF reprend les effectifs par motif.

Rejeu Davasse en lecture seule avec `qualify_alpha_picks` : 491 cycles, 422 créations T5 et 70 passages à vérifier. Parmi les 69 lignes individuelles, 41 UNKNOWN CB1, 3 rejets de codes multiples sur CB1 et 25 codes lus sans création T5 retrouvée. Le passage 176028 reste dans « Fin du cycle non retrouvée ». Le bilan passe de 230 à 231 prises qualifiées grâce à l’IdA 175846 : lecture L.115304, création L.115705, mesures L.115794, validation L.115799 et retrait L.115854 vérifiés.

Vérifications : `python -B TraceAlphaViewer/Tools/validate_omega_analysis.py -q` (23 tests) et `python -B TraceAlphaViewer/Tools/validate_cb1_scenarios.py -q` (10 tests) réussis. Les deux premières fixtures omettaient les transitions entre boîtes et ont été corrigées. Les contrôles couvrent le seuil de recul, les frontières, le repli en cas d’écart, la pagination, la navigation et le PDF. `npm.cmd run build`, `node --check`, `python -m py_compile` et `git diff --check` réussis. Suite générale non relancée. Le détail s’applique à la prochaine génération du rapport. Les traces et rapports existants sont conservés. EXE non reconstruit.

## 2026-12-01 — Lectures multiples CB1 et disparition de C4

Demande : distinguer « Plusieurs codes lus sur CB1 » du UNKNOWN générique et ajouter « Disparition de C4 », sans déduire une prise manuelle ni une panne de capteur. Travail dans TraceAlphaViewer, générateur du rapport Davasse, et non dans APviewer. Les consignes et les sections pertinentes du référentiel ont été consultées. Les nombreux changements préexistants du dépôt ont été conservés, sans commit, indexation Git ou réinitialisation.

Cause du manque de précision : le bilan regroupait les résultats UNKNOWN par lecteur ; les cycles conservent plusieurs relectures après échec de transfert, mais leurs anciennes preuves ne permettaient pas de décrire séparément chaque tentative dans le rapport. Le compteur Hist_LectCB peut être réutilisé et n’est pas une identité de boîte.

### Livré

- Observateur CB1 par tentative, alimenté dans le parcours d’identification existant : lancement, lecture, nombre de codes, rejet de références différentes, résultat, présence/disparition C4 et issue du transfert. Les frontières de fichier et de segment empêchent les rapprochements croisés. Les règles de constitution des cycles et les modules accélérés restent inchangés.
- Raffinement du sous-motif en `camera_multiple_cb1` uniquement sur preuve de rejet multiple et résultat UNKNOWN `ALPHA-DIF` de cette tentative. Les couples acceptés, lectures uniques et résultats connus sont exclus, ainsi que les références techniques d’une autre cause. Les UNKNOWN non expliqués restent génériques.
- Scénario distinct `camera_c4_disappearance` avec preuve de présence, absence puis échec du transfert ou clôture observée sans transfert. Un départ normal avec arrivée, un retour capteur suivi d’une reprise ou une fin de trace incomplète ne déclenche pas ce scénario. Ne pas utiliser une nouvelle boîte arrivée après l’échec pour effacer la preuve précédente.
- Champ additif `camera_scenarios` : observations par tentative, séparées des compteurs de boîtes. Chaque occurrence conserve fichier, lignes et dates ; aucun rattachement IdA sur la seule proximité. Une observation ancienne sans résultat exact associé reste navigable par sa ligne brute.
- Rapport web et secours HTML : section distincte des scénarios, détails paginés, liens vers le viewer, motifs détaillés dans le bilan. PDF : mêmes libellés, compteurs de tentatives et exemples de preuves. Bridge complété pour les nouveaux liens. Compatibilité des anciens rapports sans ce champ conservée.
- README et référentiel mis à jour. Rapport React reconstruit ; aucun EXE ou manuel reconstruit, aucun rapport utilisateur existant régénéré ou remplacé.

### Vérifications

- `python -B TraceAlphaViewer/Tools/validate_cb1_scenarios.py` : **10 tests réussis** au dernier passage ciblé. Cas de codes acceptés/rejetés, lecture unique, UNKNOWN générique, réutilisation des compteurs, tentatives distinctes, transfert normal/échoué/récupéré, retour de présence C4, absence de conclusion en fin de trace et indépendance des fichiers. Navigations de preuves vérifiées avec le bridge local ; rendu React et HTML autonome à 1440/390 px sans débordement, pagination 20/1, export PDF lu avec PDFium et ancien rapport sans section supplémentaire. Captures synthétiques sous `build/cb1-scenarios-{1440,390}.png` inspectées.
- Rejeu Davasse en lecture seule : les IdA 175911 et 175856 retrouvent les deux codes lus et le rejet de références différentes. La tentative avec C4 disparaissant à **30/11/2026 19:09:45,8** est séparée de la lecture multiple suivante à **19:10:30** rattachée au résultat final de 175862. L’ancienne tentative `ALPHA-INC-111` n’a pas reçu d’IdA inventée. Les motifs principaux et tous les compteurs du bilan précédent sont identiques ; SHA-256 de la trace inchangé avant/après. Bilans locaux `build/cb1-field-validation-20261201.json` et `build/cb1-field-validation-final-20261201.json` ; le dernier contrôle vérifie aussi l’ordre des preuves et l’absence de preuves de la relecture dans la disparition précédente.
- `npm.cmd run build` depuis `TraceAlphaViewer/report_app` : réussi. Les tests navigateur couvrent le rapport React reconstruit et le secours autonome.
- `python -B TraceAlphaViewer/Tools/validate_all.py` : **67 scripts de validation exécutés, 481 tests relevés dans le journal**, trois scripts en échec sur des assertions de libellés existants : `validate_camera_recovery.py` attend « UNKNOWN final · CB1 + CB2 » mais reçoit « Unknown » ; `validate_priority_impact.py` attend la durée C5 dans le résumé ; `validate_robot_box_counts.py` attend « 3 boîte(s) » dans le résumé du vidage. Les autres scripts terminent sans échec, avec les exclusions/skips prévus par le validateur. Journal complet local `build/cb1-validate-all-20261201.log`.
- Les trois assertions ont été rejouées dans un processus de test avec la nouvelle collecte de tentatives désactivée : **mêmes trois échecs**, aucune erreur supplémentaire (`build/cb1-existing-ui-assertions-20261201.log`). Elles ne sont pas présentées comme corrigées ni comme une réussite globale ; les présentations existantes hors périmètre n’ont pas été réécrites pour satisfaire ces attentes.
- Une première fixture de rapport ne portait pas ses métadonnées source ; corrigée dans le test. Le test navigateur attend désormais le rendu asynchrone des occurrences avant de les compter.
- `python -m py_compile` des quatre modules concernés, du nouveau validateur et des cinq points d’entrée/modèles/parser/vue/canvas prescrits par les consignes : réussi. Contrôle d’espacement `git diff --check` ciblé sur les fichiers concernés : réussi. Aucun module de la liste d’accélération Cython n’a été modifié par cette intervention ; aucun lot natif ou EXE reconstruit.

### Limites

La trace ne permet pas de garantir une cause physique de la disparition ni de rattacher chaque ancienne tentative à une IdA future. Le rapport laisse ces liens indéterminés. Les compteurs de scénarios portent sur des tentatives et peuvent recouper les passages ; ils ne s’additionnent pas au nombre de boîtes. Trois assertions d’interface de la suite générale restent ouvertes comme décrit ci-dessus. Relancer TraceAlphaViewer et produire un nouveau rapport pour utiliser les nouveaux diagnostics ; les fichiers de traces et les anciens rapports n’ont pas été modifiés.
