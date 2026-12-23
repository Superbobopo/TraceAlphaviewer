# TraceAlphaViewer

Viewer local Python/customtkinter de traces Alpha `.old`. Lancer depuis la racine avec `python TraceAlphaViewer/Main.py`. Python fait référence pour les fichiers et dossiers. Laisser le Rust résiduel hors construction, validation, parité et suppression, sauf tâche dédiée.

## Règles communes

- Limiter les changements à la demande, préserver le travail utilisateur et éditer avec `apply_patch`. Modification hors dépôt, configuration globale ou hooks uniquement sur demande explicite.
- Chercher avec `rg` dans les fichiers utiles. Regrouper les recherches indépendantes, limiter les extraits et garder les journaux détaillés et codes de sortie hors Git. Résumer les changements, contrôles et limites en fin de tâche.
- Documentation et nouveaux commentaires courts en français. Préserver l’UTF-8, les identifiants, libellés, accents, `●`, `—` et la lecture Latin-1 des traces. Corriger l’encodage localement. Consigner les nouveaux invariants utiles dans le référentiel versionné.
- Garder les traces terrain dans `traces-locales/` et les bruts intacts. Ne jamais afficher ni versionner secrets, fichiers d’authentification ou données privées hors projet. Traces hors Git, sauf petit échantillon explicitement demandé.
- Demande explicite distincte pour indexation, commit et push. Une validation requise en échec ou impossible bloque commit et push. Suivre la [procédure Git](docs/referentiel-technique.md#commit-et-push) et préserver l’index utilisateur.
- Benchmarks, contrôles visibles, reconstruction de l’EXE et génération du manuel (HTML, captures, PDF) uniquement sur demande explicite pour l’opération concernée.

## Invariants critiques

- Identité par cycle boîte : `id_alpha`, puis `id_b`, puis barcode unique. Aucune fusion ou action multiple sur le seul CIP. Préserver les provenances produit, caméra, BdD et mesures. Une recherche BdD ne prouve pas une identification caméra.
- Un fichier forme un segment indépendant pour identités, attentes et capteurs. Garder fichier et ligne source. Relire les preuves avant de conclure, sans déduire une cause d’un seul code ni un résultat du nom du fichier.
- T5 : `pT5` fournit un offset visuel, sans prouver position absolue ou mouvement physique. Préserver positions relatives, continuité et calibrages. Corriger le parser à la source, sans clamp. Garder les fantômes dans `t5_ghost_boxes`, hors boîtes actives, analyses et compteurs.
- Tk et `after` sur le thread UI, workers par file, aucun join bloquant. Annuler les travaux périmés et garder des snapshots indépendants en blocs bornés, sans parcours complet du `FrameStore` dans Tk.

## Lire et valider à la demande

- Lire uniquement les sous-sections concernées du [référentiel](docs/referentiel-technique.md). Repérer les titres avec `rg -n '^#{2,3} ' docs/referentiel-technique.md`, puis lire la plage utile. Domaines : construction/catalogue, accélération/parsing, identités, T5, interface/chargement, diagnostics, livraison web/PDF.
- [Validation et livraison](docs/referentiel-technique.md#validation-et-livraison) pour les commandes et contrôles spécialisés. Documentation seule : diff, liens et `git diff --check`. Retouche visuelle : composant touché. Correction fonctionnelle : `py_compile` et tests ciblés. Parser, identités, stockage ou chargement transversaux : compilation globale et `validate_all.py`.
- Contrôler les frames et le rendu après une correction T5. Recompiler le lot Cython et valider Python et Cython après modification d’un module accéléré. Reconstruire React après changement de ses sources, avant validation navigateur et livraison.
- Valider en arrière-plan. Réutiliser les contrôles réussis tant que les changements ne peuvent pas affecter leur résultat et signaler les contrôles pertinents impossibles.
