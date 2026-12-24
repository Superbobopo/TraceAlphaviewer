"""
Generation d'un rapport HTML local pour les diagnostics.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from itertools import chain
import html
from Models.occurrence_order import recent_proofs, order_group_evidence
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from Models.diagnostic import DiagnosticIncident, camera_report_stats, alpha_reset_severity, t2_c4_error_severity
from Models.state import MachineState
from Models.measurement_analysis import analyze_measurements, representative_samples, dimension_findings
from Models.robot_drain import t5_priority_score, drain_metric_text, drain_period_text, format_trace_duration
from Models.dimension_check import ORIENTATION_CATEGORIES, dimension_severity
from Models.robot_drain import drain_is_critical, normalize_robot_incidents
from Models.robot_drain import drain_box_text
from Models.c2_analysis import signal_metric_text
from Models.c5_analysis import c5_metric_text
from Models.priority_impact import order_impact, prepare_impact, IMPACT_CODES
from Models.alpha_messages import (BOX_LOOP, DIMENSIONS_REFUSED, HOST_REFUSED, MESSAGE_CODES, T3_LOST, host_lines,
                                   host_metrics, loop_lines, lost_lines, lost_metrics, message_severity,
                                   metric_text as message_metric_text, plural, refusal_lines)
from Models.box_loops import loop_metrics, refusal_metrics
from Models.alpha_enrichment import (CAMERA_MUTE, CAMERA_SETTING, annotate, base_incidents, box_notes, enrich_cameras,
                                     enrich_groups, is_base_code, looping_boxes, lost_origins, public_base, refused_boxes)
from Models.trace_observations import OBSERVATION_CODES, observation_metric_text, observation_is_priority
from Models.diagnostic_summary import normalize_summary_incidents, t4_metric_text, T4_CHECK, T4_SYMPTOM, repeated_fault_severity
from Models.health_radar import build_health_radar, impact_color
from Models.robot_drain import drain_compact_box_text, drain_box_ratio


_SEVERITY_LABELS = {
    "error": "CRITIQUE",
    "warning": "ALERTE",
    "info": "INFO",
}

_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_REFERENCE_REJECTION_CODES = {'REFERENCE_ABSENT', 'REFERENCE_NON_ALPHATISABLE'}
_SIGNAL_CODES = {'C2_SIGNAL_ANOMALY', 'C3_SIGNAL_ANOMALY'}
_STRUCTURED_PROOF_CODES = _REFERENCE_REJECTION_CODES | _SIGNAL_CODES | {'C5_SIGNAL_ANOMALY', 'T5_DRIVE_SUSPECTED', 'T5_BOX_REMOVED_UNMEASURED'} | OBSERVATION_CODES | MESSAGE_CODES

_FAMILY_LABELS = {
    "motors": "Communication moteurs",
    "all": "Tout",
    "critical": "Critique",
    "t2": "T2/C4/T3",
    "t4": "T4/C6",
    "t5": "T5/C9",
    "camera": "Cameras",
    "references": "Références",
    "dimensions": "Dimensions",
    "robot": "Robot/vidage",
    "system": "Carte Alpha",
    "host": "Logiciel pharmacie (HOST)",
    "other": "Autre",
}

_DIMENSION_CODES = {"ORIENTATION", "T4_LENGTH", "T5_HEIGHT", "T5_WIDTH", "GLOBAL"}
_REPORT_APP_DIR = Path(__file__).resolve().parents[1] / "report_app"
_REPORT_APP_BUILD_DIR = _REPORT_APP_DIR / "out"


def reports_dir() -> Path:
    from Models.report_storage import desktop_reports_dir
    return desktop_reports_dir()


def _clean(text: object) -> str:
    return " ".join(str(text or "").split())


def _shorten(text: object, max_len: int = 170) -> str:
    value = _clean(text)
    if len(value) <= max_len:
        return value
    return value[: max_len - 3].rstrip() + "..."


def _duration_label(start: float, end: float) -> str:
    duration = max(0, int(end - start))
    minutes, seconds = divmod(duration, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{seconds:02d}s"
    if minutes:
        return f"{minutes}m{seconds:02d}s"
    return f"{seconds}s"


def _metric_from_summary(summary: str, code: str, occurrence_count: int, metrics=None) -> str:
    metrics = metrics or {}
    if code in MESSAGE_CODES:
        return message_metric_text(code, occurrence_count)
    if is_base_code(code):
        return str(metrics.get('base_text') or summary)
    if code == '-88' and 'max_24h_count' in metrics:
        return f"{occurrence_count} tentative(s) en erreur · {metrics['max_24h_count']} au maximum sur 24 h"
    if code == '-43' and 'confirmed_recovery_count' in metrics:
        return summary
    if code == 'T5_BOX_REMOVED_UNMEASURED':
        from Models.t5_removal_analysis import metric_text
        return metric_text(occurrence_count, metrics)
    if code == 'T5_DRIVE_SUSPECTED':
        return f"{occurrence_count} boîte(s) sans mesures T5 exploitables, puis supprimée(s)"
    if code == 'diffT4':
        return t4_metric_text(metrics, occurrence_count)
    if code in OBSERVATION_CODES and metrics.get('observation_metrics_version'):
        return observation_metric_text(code,metrics)
    if code == 'DemVidageComplet' and metrics.get('day'):
        return drain_metric_text(metrics)
    if code in _SIGNAL_CODES and metrics:
        return signal_metric_text(metrics, code.split('_', 1)[0])
    if code == 'C5_SIGNAL_ANOMALY' and metrics.get('c5_metrics_version'):
        return c5_metric_text(metrics)
    if code == 'ALPHA_CARD_RESET' and 'trace_duration' in metrics:
        return f"{occurrence_count} reset(s) sur {metrics['trace_duration']} de trace"
    if code == 'UNKNOWN' and metrics.get('total_boxes'):
        total = metrics['total_boxes']
        return f"{occurrence_count} unknown / {total} boites ({100 * occurrence_count / total:.1f}%)"
    if code in _REFERENCE_REJECTION_CODES:
        total = metrics.get('total_boxes', 0)
        population = f" / {total} passages" if total else ''
        return f"{occurrence_count} boîte(s){population} · {metrics.get('reference_count', 0)} référence(s)"
    if code == 'CAM-NO-READ' and 'missing_cameras' in metrics:
        return 'cameras sans lecture: ' + ', '.join(metrics['missing_cameras'])
    if code == "ALPHA_CARD_RESET":
        match = re.search(r"(\d+) reset(?:\(s\))? carte Alpha .*? sur ([^.]+?) de trace", summary)
        if match:
            return f"{match.group(1)} reset(s) sur {match.group(2)} de trace"
        return f"{occurrence_count} reset(s) carte Alpha"
    if code == "UNKNOWN":
        match = re.search(
            r"(\d+) boite\(s\) unknown confirmee\(s\) CB1\+CB2 sur (\d+) boite\(s\) passees \(([^)]+)\)",
            summary,
        )
        if match:
            return f"{match.group(1)} unknown / {match.group(2)} boites ({match.group(3)})"
    if code == "CAM-NO-READ":
        match = re.search(r"Camera\(s\) sans reussite observee .*?: (.+?)\.", summary)
        if match:
            return f"cameras sans lecture: {match.group(1)}"
    if code == "C9_WIDTH_INVALID":
        return f"{occurrence_count} largeur(s) <2 mm avec C9 actif"
    if code == "CUBESTOP_C4_BLOCKED":
        return f"{occurrence_count} tentative(s) EA->T3 bloquee(s)"
    return f"{occurrence_count} occurrence(s)"


def _family_for(belt: str, code: str, title: str) -> str:
    if code=='MOTOR_COMM':return 'motors'
    if code=='DP_MISSING':return 'references'
    if code == HOST_REFUSED:
        return 'host'
    text = f"{belt} {code} {title}".upper()
    if code == 'DemVidageComplet':
        return 'robot'
    if code == "ALPHA_CARD_RESET":
        return "system"
    if code == 'C5_SIGNAL_ANOMALY':
        return 't2'
    if code == 'TURNTABLE_COMMAND':
        return 'robot'
    if code in _REFERENCE_REJECTION_CODES:
        return 'references'
    if code in _DIMENSION_CODES:
        return "dimensions"
    if code in {"UNKNOWN", "CAM-NO-READ"} or belt == "IDENTIF":
        return "camera"
    if code == "CUBESTOP_C4_BLOCKED" or belt in {"EA", "T2"} or (belt == "T3" and code in {"-43", "-48", "T3_WEIGHT", T3_LOST}):
        return "t2"
    if code == "C9_WIDTH_INVALID" or "C9" in text or belt == "T5":
        return "t5"
    if belt == "T4" or code in {"C6", "DIFFT4"} or "C6" in text:
        return "t4"
    if "VIDAGE" in text or "ROBOT" in text:
        return "robot"
    return "other"


def _action_label(code: str, belt: str, title: str) -> str:
    if code == 'T5_BOX_REMOVED_UNMEASURED':
        return 'Vérifier les détections et les transferts amont, puis le passage réel sur T5.'
    if code == 'T5_DRIVE_SUSPECTED':
        return "Vérifier le mouvement réel de T5 et son entraînement mécanique."
    if code == 'diffT4':
        return T4_CHECK
    if code in _SIGNAL_CODES | {'C5_SIGNAL_ANOMALY'}:
        return f"Contrôler un obstacle devant {code.split('_', 1)[0]}, sa propreté, son alignement et son câblage."
    if code == 'REFERENCE_NON_ALPHATISABLE':
        return 'Vérifier la fiche du produit et la raison de son exclusion Alpha.'
    if code in _REFERENCE_REJECTION_CODES:
        return ('Faire passer cette référence par la zone de chargement manuel pour créer sa fiche '
                'avant son utilisation dans l’Alpha.')
    if code == "ALPHA_CARD_RESET":
        return "Verifier shunts CubeStop/balance et alimentation Alpha"
    if code == "C9_WIDTH_INVALID":
        return "Verifier C9 et le passage boite sur T5"
    if code == "CUBESTOP_C4_BLOCKED":
        return "Verifier CubeStop, C4 et ejecteur vers T3"
    if code == "UNKNOWN":
        return "Controler les cameras et lectures Datamatrix"
    if code == "CAM-NO-READ":
        return "Verifier la camera sans lecture"
    if code == "ORIENTATION":
        return "Controler l'orientation physique des boites"
    if code == "GLOBAL":
        return "Chercher blocage, tassage T5 ou mesure perturbee"
    if code == "T5_WIDTH":
        return "Verifier la mesure largeur C9/T5"
    if code == "T5_HEIGHT":
        return "Verifier le capteur hauteur LzB"
    if code in {"T4_LENGTH", "diffT4"} or belt == "T4":
        return "Verifier C6, entrainement et longueur T4"
    if "Vidage" in title or "VIDAGE" in code.upper():
        return "Analyser vidage T5 et prise robot"
    return _shorten(title, 90)


def _impact_label(code: str, belt: str) -> str:
    if code == 'T5_DRIVE_SUSPECTED':
        return "Après une mesure T4 et un transfert confirmé, les mesures T5 échouent et la boîte est supprimée informatiquement."
    if code == 'diffT4':
        return T4_SYMPTOM
    if code == 'C5_SIGNAL_ANOMALY':
        return 'Instabilité C5 et cycles non mesurés ; boîte fantôme probable si la chaîne C6/T5 est établie.'
    if code in _SIGNAL_CODES:
        return f"Instabilité {code.split('_', 1)[0]} ou blocage du vidage confirmé par un état complet des capteurs."
    if code == 'REFERENCE_NON_ALPHATISABLE':
        return 'Le CIP est lu, mais la référence non alphatisable est rejetée avec une référence technique unknown.'
    if code in _REFERENCE_REJECTION_CODES:
        return 'Le CIP est lu, mais la référence absente des tables est rejetée avec une référence technique unknown.'
    if code == "C9_WIDTH_INVALID":
        return "La largeur T5 est invalide alors que C9 detecte une presence ; la boite peut etre mal mesuree ou mal passee."
    if code == "CUBESTOP_C4_BLOCKED":
        return "Le passage EA/C4 vers T3 ne se libere pas ; la boite reste sur C4 malgre la demande de transfert."
    if code == "UNKNOWN":
        return "Des boites sortent sans reference fiable ; le tri et le suivi produit deviennent incertains."
    if code == "CAM-NO-READ":
        return "Une camera attendue ne contribue pas ; les non lectures risquent d'augmenter."
    if code == "ORIENTATION":
        return "Les dimensions suggerent une autre orientation ou un sens indecidable ; verifier la presentation physique."
    if code == "GLOBAL":
        return "Plusieurs dimensions ne collent pas a la BdD ; suspicion blocage, mauvais tassement ou capteur perturbe."
    if code == "T5_WIDTH":
        return "La largeur mesuree sur T5/C9 ne colle pas a la reference ; verifier C9 et le mouvement T5."
    if code == "T5_HEIGHT":
        return "La hauteur mesuree ne colle pas a la reference ; verifier LzB et son parametrage."
    if code == "T4_LENGTH" or code == "diffT4" or belt == "T4":
        return "La longueur T4 peut etre fausse ; verifier C6, moteur, rouleau et entrainement."
    if belt == "T5":
        return "Le cycle T5 peut perturber la mesure ou la prise robot."
    return "Ce diagnostic demande un controle terrain avant de conclure."


def _business_lines(summary: str, code: str) -> list[str]:
    if code in _STRUCTURED_PROOF_CODES:
        return [summary]
    if code == "UNKNOWN":
        lines: list[str] = []
        attribution = re.search(r"Attribution unknown finales: ([^.]+)\.", summary)
        zero_codes = re.search(r"(CB1 0 code: [^.]+; CB2 0 code: [^.]+)\.", summary)
        cameras = re.search(r"(CB1 cameras reussies: [^.]+; CB2 cameras reussies: [^.]+)\.", summary)
        for match in (attribution, zero_codes, cameras):
            if match:
                lines.append(match.group(1))
        return lines or [_shorten(summary, 220)]
    if code == "CAM-NO-READ":
        match = re.search(r"Camera\(s\) sans reussite observee .*?: (.+?)\.", summary)
        return [f"Camera(s) a verifier: {match.group(1)}"] if match else [_shorten(summary, 220)]
    if code == "C9_WIDTH_INVALID":
        return ["Largeur T5 <2 mm avec C9 actif: suspicion forte C9/T5."]
    if code == "CUBESTOP_C4_BLOCKED":
        return ["CubeStop commande HAUT, transfert EA->T3 demande, mais C4 reste actif et C5 ne voit pas la boite."]
    if code == 'DemVidageComplet':
        return []
    if code == "T5_STALE_UNMEASURED_BOX":
        return ["Boite T5 non mesuree reste en base et provoque des manques de place."]
    if code == "ORIENTATION":
        return ["Orientation probable ou indecidable d'apres les dimensions : boite exclue du bilan, presentation a verifier."]
    return [_shorten(summary, 220)]


def _ratio(count: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return count / total


def _affected_label(count: int, total: int) -> str:
    if total <= 0:
        return f"{count} occurrence(s)"
    return f"{count}/{total} boites ({_ratio(count, total) * 100:.1f}%)"


def _stale_t5_box_id(summary: str) -> str:
    match = re.search(r"\bIdA:(\d+)", summary)
    return match.group(1) if match else "?"


def _stale_t5_box_metric(group: dict[str, object], total_boxes: int) -> str:
    incidents = list(group.get("incidents", []))
    box_ids = [
        _stale_t5_box_id(str(incident.get("summary", "")))
        for incident in incidents
        if isinstance(incident, dict)
    ]
    box_ids = [box_id for box_id in box_ids if box_id != "?"]
    box_count = len(box_ids) or int(group.get("incident_count", 0))
    message_count = int(group.get("occurrence_count", 0))
    ids = f": {', '.join(box_ids)}" if box_ids else ""
    total = f" | {total_boxes} boites vues trace" if total_boxes > 0 else ""
    return (
        f"{box_count} boite(s) T5 non mesuree(s){ids} | "
        f"{message_count} messages \"pas assez de place\"{total}"
    )


def _stale_t5_business_lines(group: dict[str, object]) -> list[str]:
    incidents = list(group.get("incidents", []))
    lines = ["Gravite: blocage complet T5, pas volume de boites touchees."]
    for incident in incidents:
        if not isinstance(incident, dict):
            continue
        box_id = _stale_t5_box_id(str(incident.get("summary", "")))
        count = int(incident.get("count", 0) or 0)
        if box_id != "?" and count:
            lines.append(f"IdA {box_id}: {count} messages \"pas assez de place\".")
    lines.append("Impact: empeche la mesure/repos des boites suivantes.")
    return lines


def _field_zone_label(group: dict[str, object]) -> str:
    belt = str(group["belt"])
    code = str(group["code"])
    if code == 'T5_DRIVE_SUSPECTED':
        return 'T5 entraînement'
    if code == 'diffT4':
        return 'T4/C6'
    if code == 'C5_SIGNAL_ANOMALY':
        return 'T3/C5'
    if code == "ALPHA_CARD_RESET":
        return "Carte Alpha"
    if belt == "T2" and code == "-88":
        return "T2/C4"
    if belt == "T3" and code == "-48":
        return "T3/C4"
    if belt == "T3" and code == "-43":
        return "T3/C4"
    if code == "CUBESTOP_C4_BLOCKED":
        return "T2/C4/T3"
    if code == "C9_WIDTH_INVALID" or code == "T5_WIDTH":
        return "T5/C9"
    if code == "T5_STALE_UNMEASURED_BOX":
        return "T5 blocage"
    if code in _DIMENSION_CODES:
        return "Dimensions"
    return str(group["family_label"])


def _field_explanation(group: dict[str, object], total_boxes: int, c9_massive: bool) -> tuple[str, str, str]:
    code = str(group["code"])
    if code == 'T5_BOX_REMOVED_UNMEASURED':
        return (str(group['metric']),
                'Suppression informatique observée ; ni évacuation physique ni panne mécanique prouvée. '
                'Critique dès 5 suppressions sur 2 heures glissantes dans un même segment.',
                str(group['action']))
    if code == 'T5_DRIVE_SUSPECTED':
        return (str(group['metric']),
                "Cause mécanique à vérifier. Critique dès 5 cas en 2 h d’activité boîte observée.",
                str(group['action']))
    if code == 'diffT4':
        return str(group['metric']), T4_SYMPTOM, T4_CHECK
    if code == 'TURNTABLE_COMMAND':
        return str(group['symptom']), str(group['symptom']), str(group['checks'][0])
    if code in (CAMERA_MUTE, CAMERA_SETTING):
        return str(group['metric']), str(group['symptom']), str(group['checks'][0])
    if code in MESSAGE_CODES or is_base_code(code):
        return str(group['symptom']), str(group['symptom']), str(group['checks'][0])
    if code in OBSERVATION_CODES:
        return str(group['metric']),str(group['symptom']),str(group['checks'][0])
    if code == 'DemVidageComplet':
        return (str(group['summary']) + ' · ' + str(group.get('trace_period', 'Dates indisponibles')) + ' · ' + drain_box_text(group['metrics']),
                "Le robot demande de vider tout T5 apres un incident de prise ; la cause reste a confirmer.",
                "Comparer deplacement commande/reel T5, presentation des boites et position physique de l'Alpha.")
    if code == 'C5_SIGNAL_ANOMALY':
        return (c5_metric_text(group['metrics']) if group['metrics'].get('c5_metrics_version') else str(group['summary']),
                "Un refus ou un état d'erreur persistant peut bloquer T3→T4. La présence prolongée de la même boîte et la cause mécanique restent à vérifier.",
                str(group['action']))
    belt = str(group["belt"])
    count = int(group["occurrence_count"])
    ratio = _ratio(count, total_boxes)

    if code in _SIGNAL_CODES:
        sensor = code.split('_', 1)[0]
        idle = 'C3 et C4' if sensor == 'C2' else 'C2 et C4'
        blocked = int(group.get('metrics', {}).get('drain_relaunches', 0))
        return (
            (f'Blocage du vidage confirmé : {sensor} seul actif lors des relances.' if blocked else
             f'{sensor} alterne durablement sans progression T2 attestée, {idle} à zéro.'),
            'Consulter les épisodes, leurs états capteurs et la reprise observée.',
            str(group['action']),
        )
    if code in _REFERENCE_REJECTION_CODES:
        return (
            ('Le CIP est décodé, mais la référence est explicitement non alphatisable.'
             if code == 'REFERENCE_NON_ALPHATISABLE' else
             'Le CIP est décodé, mais la référence est absente et sa création par l’Alpha est refusée.'),
            'Le passage reste en référence technique unknown ; il est exclu des UNKNOWN de décodage.',
            str(group['action']),
        )

    if code == "ALPHA_CARD_RESET":
        if count <= 0:
            return (
                "Le compteur d'uptime Alpha ne redescend pas pendant la trace.",
                "Aucun redemarrage spontane de la carte n'est observe.",
                "Aucune action requise sur la base de ce compteur.",
            )
        return (
            "Le compteur d'uptime de la carte Alpha chute et repart pres de zero.",
            "La carte Alpha redemarre en fonctionnement, ce qui peut interrompre completement le cycle machine.",
            "Verifier les shunts CubeStop/balance, puis le cablage, les masses et l'alimentation Alpha.",
        )

    if code == "C9_WIDTH_INVALID":
        return (
            "La largeur lue sur T5 est quasi nulle alors que C9 voit une boite.",
            "C9 perturbe, mauvais passage devant C9, mauvais tassement T5 ou boites bloquees avant butee.",
            "Controler C9, le passage devant C9 et le tassage T5 avant de relancer en production.",
        )
    if code == "T5_STALE_UNMEASURED_BOX":
        return (
            "Une boite reste non mesuree dans la base T5 et se deplace avec les mouvements collectifs.",
            "Le T5 manque de place pour mesurer/repositionner les boites suivantes sans pousser cette boite trop loin.",
            "Retrouver la boite indiquee par IdA, verifier son blocage physique puis vider ou corriger l'etat T5 avant reprise.",
        )
    if code == "CUBESTOP_C4_BLOCKED":
        return (
            "Le CubeStop est commande en haut pour liberer le passage vers T3, mais C4 reste actif.",
            "La boite ne quitte pas C4: volet CubeStop suspect, ejecteur inefficace, blocage mecanique ou C4 faux actif.",
            "Observer le CubeStop pendant la commande HAUT, verifier l'ejecteur C4, le rail vers T3 et le capteur C4.",
        )
    if code == "GLOBAL":
        return (
            "Plusieurs dimensions mesurées ne correspondent pas aux dimensions attendues dans la base de données (BdD).",
            "Boite bloquee, mauvais tassage T5, mesure perturbee par une boite precedente, probleme mecanique T4/T5 ou capteur.",
            "Chercher un blocage physique et verifier C6, C9, LzB ainsi que l'entrainement T4/T5.",
        )
    if code == "T4_LENGTH":
        return (
            "La longueur mesurée sur T4, avec le capteur C6, est trop courte ou trop longue par rapport à la dimension attendue dans la base de données.",
            "Le sens et la régularité des écarts aident à choisir les contrôles ; ils ne prouvent pas une cause à eux seuls.",
            "Comparer les écarts en moins et en trop, puis suivre les pistes du bilan de longueur.",
        )
    if code == "T5_HEIGHT":
        return (
            "La hauteur mesurée sur T5 ne correspond pas à la hauteur attendue dans la base de données.",
            "La mesure de hauteur ou la présentation de la boîte peut être perturbée.",
            "Vérifier le capteur de hauteur LzB, sa fixation et son paramétrage.",
        )
    if code == "T5_WIDTH":
        action = "Traiter avec le probleme C9 massif deja detecte." if c9_massive else "Verifier C9/T5 et refaire une mesure controlee."
        return (
            "La largeur mesurée sur T5, avec le capteur C9, ne correspond pas à la largeur attendue dans la base de données.",
            "Suspicion mesure C9/T5 ou passage boite incorrect devant C9.",
            action,
        )
    if belt == "T2" and code == "-88":
        return (
            "Le transfert signale une boîte déjà présente au niveau du capteur C4.",
            "Boite bloquee sur C4, ejecteur qui n'ejecte pas, C4 faux actif ou cubestop qui ne laisse pas passer.",
            "Verifier C4, l'ejecteur, le capteur C4 et le cubestop. Critique a partir de 10 occurrences sur 24 h glissantes.",
        )
    if belt == "T3" and code == "-43":
        return (
            "T3 signale une boite coincee pendant le transfert EA/C4 vers T3.",
            "Boite bloquee sur C4, ejecteur inefficace, C4 faux actif ou CubeStop qui ne remonte pas vraiment.",
            "Verifier le mouvement reel du CubeStop, l'ejecteur C4, le rail vers T3 et le capteur C4.",
        )
    if belt == "T3" and code == "-48":
        return (
            "T3 attend une boite venant de C4 mais l'evenement est isole dans cette trace.",
            "Ejection/transfert C4 ponctuel a verifier, sans preuve de blocage massif si une seule occurrence.",
            "Surveiller la recurrence ; ne pas traiter comme critique sur une occurrence isolee.",
        )
    if code == "ORIENTATION":
        return (
            "Une autre orientation explique mieux les mesures, ou le sens reste indecidable.",
            "La presentation physique reste a verifier avant d'interpreter ces ecarts comme un defaut de mesure.",
            "Verifier la presentation physique de la reference.",
        )
    if ratio >= 0.10 and code in _DIMENSION_CODES:
        return (
            "Anomalie dimensionnelle recurrente.",
            "Mesure ou presentation boite instable.",
            "Verifier la zone de mesure correspondant a l'axe en erreur.",
        )
    return (
        str(group["symptom"] or group["impact"]),
        "Controle terrain recommande avant conclusion.",
        str(group["action"]),
    )


def _field_severity_for(group: dict[str, object], total_boxes: int, c9_massive: bool) -> str:
    code = str(group["code"])
    if code == 'T5_BOX_REMOVED_UNMEASURED':
        from Models.t5_removal_analysis import severity
        return severity(group.get('metrics') or {})
    if code == 'T5_DRIVE_SUSPECTED':
        from Models.t5_drive_analysis import drive_severity
        metrics = group.get('metrics') or {}
        return drive_severity(metrics.get('max_2h_active_count', 0))
    belt = str(group["belt"])
    count = int(group["occurrence_count"])
    ratio = _ratio(count, total_boxes)

    if code == "ALPHA_CARD_RESET":
        return alpha_reset_severity(count, group.get('metrics') or {})
    if code in MESSAGE_CODES:
        return message_severity(group)
    if is_base_code(code):
        return str(group['metrics'].get('field_severity', 'info'))
    if code == 'DemVidageComplet':
        return 'error' if drain_is_critical(group.get('metrics')) else 'info'

    if code == "C9_WIDTH_INVALID":
        return "error" if count >= 5 or ratio >= 0.10 else "warning"
    if code in {'T5_STALE_UNMEASURED_BOX', 'MOTOR_COMM'}:
        return repeated_fault_severity(group)
    if code == "CUBESTOP_C4_BLOCKED":
        return "error" if count >= 2 or str(group["severity"]) == "error" else "warning"
    if code in _DIMENSION_CODES and code != "ORIENTATION":
        comparable = int(group.get("measurement_stats", {}).get("comparable_count", 0))
        return dimension_severity(count, comparable)
    if belt == "T2" and code == "-88":
        return t2_c4_error_severity(group.get('metrics') or {})
    if belt == "T3" and code == "-43":
        return "error" if count >= 2 else "warning"
    if belt == "T3" and code == "-48":
        return "warning" if count > 1 else "info"
    if code == "ORIENTATION":
        return "warning"
    if code in {"UNKNOWN", "CAM-NO-READ", "REFERENCE_ABSENT", "REFERENCE_NON_ALPHATISABLE"}:
        return "warning"
    if code in _DIMENSION_CODES:
        return "warning"
    if str(group["severity"]) == "error" and str(code).startswith("-"):
        return "warning"
    return str(group["severity"])


def _field_priority_score(group: dict[str, object]) -> int:
    shared = (None if group['code'] == 'T5_STALE_UNMEASURED_BOX' else
              t5_priority_score(str(group['code']), str(group['field_severity']),
                                int(group['occurrence_count']), group.get('metrics')))
    if shared is not None:
        return shared
    severity_score = {"error": 500, "warning": 190, "info": 80}.get(str(group["field_severity"]), 0)
    code = str(group["code"])
    belt = str(group["belt"])
    code_bonus = {
        "T5_DRIVE_SUSPECTED": 140,
        "READER_SILENT": 120,
        "CAMERA_MUTE": 125,
        "HOST_REFUSED": 70,
        "BOX_LOOP": 80,
        "C9_WIDTH_INVALID": 100,
        "T5_STALE_UNMEASURED_BOX": 20,
        "CUBESTOP_C4_BLOCKED": 110,
        "ALPHA_CARD_RESET": 130,
        "GLOBAL": 90,
        "T5_WIDTH": 75,
        "UNKNOWN": 65,
        "REFERENCE_ABSENT": 65,
        "REFERENCE_NON_ALPHATISABLE": 65,
        "CAM-NO-READ": 60,
        "T4_LENGTH": 55,
        "T5_HEIGHT": 55,
        "ORIENTATION": 35,
    }.get(code, 0)
    if belt == "T2" and code == "-88":
        code_bonus = 70
    elif belt == "T3" and code == "-48":
        code_bonus = 20
    count = int(group["occurrence_count"])
    if code == 'T5_STALE_UNMEASURED_BOX':
        impact = group.get('priority_impact') or prepare_impact(group.get('incidents', []))
        count = impact.get('cycles', 0)
    measurement_bonus = (round(1000 * float(group.get("affected_ratio", 0)))
                         if code in _DIMENSION_CODES and code != "ORIENTATION" and count >= 10 else 0)
    return severity_score + code_bonus + min(count, 60) + measurement_bonus


def _apply_field_severity(grouped: list[dict[str, object]], total_boxes: int) -> None:
    def is_massive_c9(group: dict[str, object]) -> bool:
        count = int(group["occurrence_count"])
        return str(group["code"]) == "C9_WIDTH_INVALID" and (count >= 5 or _ratio(count, total_boxes) >= 0.10)

    c9_massive = any(is_massive_c9(group) for group in grouped)
    for group in grouped:
        count = int(group["occurrence_count"])
        severity = _field_severity_for(group, total_boxes, c9_massive)
        explanation, impact, action = _field_explanation(group, total_boxes, c9_massive)
        if group['code'] in {'T5_STALE_UNMEASURED_BOX', 'MOTOR_COMM'}:
            threshold = 3 if group['code'] == 'MOTOR_COMM' else 10
            unit = 'épisodes avec défaut explicite' if group['code'] == 'MOTOR_COMM' else 'cycles de boîtes distincts'
            explanation += f' Priorité terrain : alerte ; critique à partir de {threshold} {unit} sur 24 h glissantes dans un même fichier. Les répétitions de messages ne sont pas des incidents supplémentaires.'
        if group['code'] in IMPACT_CODES:
            group['priority_impact'] = prepare_impact(group['incidents'])
            if not group['priority_impact']['available']:
                explanation += ' · ' + group['priority_impact']['note']
        group["field_severity"] = severity
        group["field_severity_label"] = _SEVERITY_LABELS.get(severity, severity.upper())
        group["field_zone_label"] = _field_zone_label(group)
        if str(group["code"]) == "T5_STALE_UNMEASURED_BOX":
            group["affected_ratio"] = 0.0
            group["affected_label"] = _stale_t5_box_metric(group, total_boxes)
        elif str(group["code"]) == "ALPHA_CARD_RESET":
            group["affected_ratio"] = 0.0
            group["affected_label"] = str(group["metric"])
        elif str(group['code']) in _DIMENSION_CODES:
            population = group.get('measurement_stats', {})
            total = population.get('comparable_count', 0)
            if group['code'] == 'ORIENTATION':
                total += sum(population.get('excluded', {}).get(key, 0)
                             for key in ('orientation', 'orientation_uncertain'))
            group['affected_ratio'] = _ratio(count,total)
            group['affected_label'] = _affected_label(count,total)
            if group.get('requires_regeneration'):
                group['affected_label'] = 'Ancienne analyse des axes — rechargez la trace et régénérez le rapport'
            if group['code'] != 'ORIENTATION' and population and group.get('checks'):
                impact = 'Examiner les écarts par dimension et par produit ; la comparaison seule ne prouve pas une cause.'
                action = group['checks'][0]
                group['impact'] = impact
                group['action'] = action
        else:
            group['affected_ratio'] = _ratio(count,total_boxes) if str(group['code']) == 'UNKNOWN' else 0
            group['affected_label'] = str(group['metric'])
        group["field_explanation"] = explanation
        group["field_impact"] = impact
        group["field_action"] = action
        group["field_priority"] = _field_priority_score(group)


def _priority_score(group: dict[str, object]) -> int:
    shared = t5_priority_score(str(group['code']), str(group['severity']),
                               int(group['occurrence_count']), group.get('metrics'))
    if shared is not None:
        return shared
    severity_score = {"error": 500, "warning": 190, "info": 80}.get(str(group["severity"]), 0)
    code = str(group["code"])
    code_bonus = {
        "C9_WIDTH_INVALID": 95,
        "CUBESTOP_C4_BLOCKED": 100,
        "ALPHA_CARD_RESET": 120,
        "UNKNOWN": 85,
        "REFERENCE_ABSENT": 85,
        "REFERENCE_NON_ALPHATISABLE": 85,
        "CAM-NO-READ": 80,
        "GLOBAL": 70,
        "T5_WIDTH": 60,
        "T4_LENGTH": 55,
        "T5_HEIGHT": 55,
        "diffT4": 45,
        "C6": 45,
    }.get(code, 0)
    return severity_score + code_bonus + min(int(group["occurrence_count"]), 50)


def _incident_payload(incident: DiagnosticIncident) -> dict[str, object]:
    return {
        "severity": incident.severity,
        "severity_label": _SEVERITY_LABELS.get(incident.severity, incident.severity.upper()),
        "title": incident.title,
        "belt": incident.belt or "-",
        "code": incident.code or "-",
        "first_line": incident.first_line,
        "last_line": incident.last_line,
        "start_time_str": incident.start_time_str,
        "end_time_str": incident.end_time_str,
        "duration": 'Première et dernière occurrences ; durée de blocage non déduite de ces bornes',
        "count": incident.count,
        "summary": incident.summary,
        "symptom": incident.symptom,
        "probable_causes": incident.probable_causes,
        "checks": incident.checks,
        "confidence": incident.confidence or "-",
        "event_lines": incident.event_lines,
        "measurement_stats": incident.measurement_stats,
        "examples": incident.examples,
        "metrics": incident.metrics,
    }


def _group_incidents(incidents: list[DiagnosticIncident]) -> list[dict[str, object]]:
    groups: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for incident in incidents:
        key = (incident.severity, incident.belt, incident.code, incident.title)
        group = groups.get(key)
        if group is None:
            belt = incident.belt or "-"
            code = incident.code or "-"
            family = _family_for(belt, code, incident.title)
            groups[key] = {
                "severity": incident.severity,
                "severity_label": _SEVERITY_LABELS.get(incident.severity, incident.severity.upper()),
                "belt": belt,
                "code": code,
                "title": incident.title,
                "family": family,
                "family_label": _FAMILY_LABELS.get(family, "Autre"),
                "first_line": incident.first_line,
                "last_line": incident.last_line,
                "start_time": incident.start_time,
                "end_time": incident.end_time,
                "start_time_str": incident.start_time_str,
                "end_time_str": incident.end_time_str,
                "incident_count": 1,
                "occurrence_count": incident.count,
                "summary": incident.summary,
                "metrics": incident.metrics,
                "symptom": incident.symptom,
                "probable_causes": list(incident.probable_causes),
                "checks": list(incident.checks),
                "confidence": incident.confidence or "-",
                "business_lines": _business_lines(incident.summary, code),
                "incidents": [_incident_payload(incident)],
            }
            continue

        group["incident_count"] = int(group["incident_count"]) + 1
        group["occurrence_count"] = int(group["occurrence_count"]) + incident.count
        group["incidents"].append(_incident_payload(incident))
        for field in ('probable_causes', 'checks'):
            group[field] = list(dict.fromkeys(group[field] + getattr(incident, field)))
        if incident.first_line < int(group["first_line"]):
            group["first_line"] = incident.first_line
            group["start_time"] = incident.start_time
            group["start_time_str"] = incident.start_time_str
        if incident.last_line > int(group["last_line"]):
            group["last_line"] = incident.last_line
            group["end_time"] = incident.end_time
            group["end_time_str"] = incident.end_time_str

    grouped = list(groups.values())
    for group in grouped:
        code = str(group["code"])
        belt = str(group["belt"])
        if code == 'T5_DRIVE_SUSPECTED':
            group['metrics'] = {'t5_drive_metrics_version': 2, 'cycle_count': group['occurrence_count'],
                                'max_2h_active_count': max(
                                    item['metrics'].get('max_2h_active_count', 0) for item in group['incidents']),
                                'cycles': [dict(item['metrics']['cycle'], source_segment=item['metrics'].get('source_segment', 0))
                                           for item in group['incidents']]}
            group['summary'] = _metric_from_summary('', code, group['occurrence_count'])
            group['business_lines'] = [group['summary'],
                                      f"Pic de {group['metrics']['max_2h_active_count']} cas en 2 h d’activité boîte."]
        if code == 'DemVidageComplet':
            group['metrics'] = dict(group['metrics'], total=group['occurrence_count'])
            group['summary'] = drain_metric_text(group['metrics'])
            group['trace_period'] = drain_period_text(group['metrics'])
            group['box_summary'] = drain_box_text(group['metrics'])
            group['evacuated_ratio'] = drain_box_ratio(group['metrics'])
            group['compact_box_summary'] = drain_compact_box_text(group['metrics'])
            group['priority_lines'] = [group['summary'].replace(' de trace', ''),
                                       group['compact_box_summary']]
            group['ratio_explanation'] = ('Part des boîtes évacuées parmi les sorties comptabilisées : '
                'évacuées / (évacuées + prises confirmées). Les prises confirmées excluent les vidages. '
                "Ce ratio ne mesure pas les tentatives de prise ratées ; les bilans incomplets restent dans le détail.")
        if code == HOST_REFUSED:
            group['metrics'] = host_metrics([row for item in group['incidents'] for row in item['metrics']['refusals']])
            group['business_lines'] = host_lines(group['metrics'])
        elif code == T3_LOST:
            group['metrics'] = lost_metrics([row for item in group['incidents'] for row in item['metrics'].get('boxes', ())])
            group['business_lines'] = lost_lines(group['metrics'])
        elif code == BOX_LOOP:
            metrics = [item['metrics'] for item in group['incidents']]
            group['metrics'] = loop_metrics([box for row in metrics for box in row['boxes']],
                                            sum(row['passage_total'] for row in metrics))
            group['occurrence_count'] = len(group['metrics']['boxes'])
            group['business_lines'] = loop_lines(group['metrics'])
        elif code == DIMENSIONS_REFUSED:
            group['metrics'] = refusal_metrics([row for item in group['incidents'] for row in item['metrics'].get('refusals', ())])
            group['business_lines'] = refusal_lines(group['metrics'])
        elif is_base_code(code) or code in MESSAGE_CODES and code != 'READER_SILENT':
            group['business_lines'] = []
        group["duration"] = _duration_label(float(group["start_time"]), float(group["end_time"]))
        group["metric"] = _metric_from_summary(str(group["summary"]), code, int(group["occurrence_count"]), group['metrics'])
        if code == "T5_STALE_UNMEASURED_BOX":
            group["business_lines"] = _stale_t5_business_lines(group)
        if code == 'C5_SIGNAL_ANOMALY' and group['metrics'].get('c5_metrics_version'):
            m = group['metrics']
            group['business_lines'] = [f"{m.get('transitions', 0)} bascules C5 · {m.get('initialization_count', 0)} initialisations",
                f"{m.get('suspect_cycle_count', 0)} boîtes fantômes probables · {m.get('virtual_creation_count', 0)} créations virtuelles explicites · {m.get('incomplete_cycle_count', 0)} associations incomplètes"]
        group["action"] = _action_label(code, belt, str(group["title"]))
        group["impact"] = _impact_label(code, belt)
        group["priority_score"] = _priority_score(group)
        group["evidence"] = (
            f"Première et dernière occurrences : {group['start_time_str']} -> {group['end_time_str']} | "
            f"L.{group['first_line']} -> L.{group['last_line']}"
        )
        group["field_severity"] = group["severity"]
        group["field_severity_label"] = group["severity_label"]
        group["field_zone_label"] = group["family_label"]
        group["affected_ratio"] = 0.0
        group["affected_label"] = group["metric"]
        group["field_explanation"] = group["impact"]
        group["field_impact"] = group["impact"]
        group["field_action"] = group["action"]
        group["field_priority"] = group["priority_score"]
    return sorted(
        grouped,
        key=lambda group: (
            _SEVERITY_ORDER.get(str(group.get("field_severity", group["severity"])), 9),
            -int(group.get("field_priority", group["priority_score"])),
            int(group["first_line"]),
        ),
    )


def _priority_groups(grouped: list[dict[str, object]]) -> list[dict[str, object]]:
    priority = order_impact(sorted(
        [group for group in grouped if observation_is_priority(group) and (group['code'] != 'DemVidageComplet'
         or drain_is_critical(group.get('metrics')))],
        key=lambda group: (-int(group.get("field_priority", group["priority_score"])), int(group["first_line"])),
    ))[:5]
    keys = {(str(g["severity"]), str(g["belt"]), str(g["code"]), str(g["title"])) for g in priority}
    for group in grouped:
        key = (str(group["severity"]), str(group["belt"]), str(group["code"]), str(group["title"]))
        important_code = str(group["code"]) in {
            "T5_DRIVE_SUSPECTED",
            "C9_WIDTH_INVALID", "CUBESTOP_C4_BLOCKED", "ALPHA_CARD_RESET",
            "GLOBAL", "T5_WIDTH", "UNKNOWN", "CAM-NO-READ", "REFERENCE_ABSENT", "REFERENCE_NON_ALPHATISABLE",
        }
        important_et = (str(group["belt"]), str(group["code"])) in {("T2", "-88"), ("T3", "-43"), ("T3", "-48")}
        if (important_code or important_et) and key not in keys:
            priority.append(group)
            keys.add(key)
    return order_impact(priority)[:8]


def _zone_summary(grouped: list[dict[str, object]]) -> list[dict[str, object]]:
    order = ["system", "motors", "references", "camera", "t2", "t4", "t5", "dimensions", "robot", "host", "other"]
    summaries: dict[str, dict[str, object]] = {
        family: {
            "family": family,
            "label": _FAMILY_LABELS.get(family, family),
            "groups": 0,
            "occurrences": 0,
            "errors": 0,
            "warnings": 0,
            "top_action": "",
        }
        for family in order
    }
    for group in grouped:
        family = str(group["family"])
        item = summaries.setdefault(family, {
            "family": family,
            "label": _FAMILY_LABELS.get(family, family),
            "groups": 0,
            "occurrences": 0,
            "errors": 0,
            "warnings": 0,
            "top_action": "",
        })
        item["groups"] = int(item["groups"]) + 1
        item["occurrences"] = int(item["occurrences"]) + int(group["occurrence_count"])
        field_severity = str(group.get("field_severity", group["severity"]))
        if field_severity == "error":
            item["errors"] = int(item["errors"]) + 1
        elif field_severity == "warning":
            item["warnings"] = int(item["warnings"]) + 1
        if not item["top_action"]:
            item["top_action"] = group.get("field_action", group["action"])
    return [summaries[family] for family in order if int(summaries[family]["groups"]) > 0]


def _verdict(counts: dict[str, int]) -> dict[str, str]:
    if counts["error"] > 0:
        return {
            "level": "critical",
            "label": "Critique",
            "title": "Points à vérifier en premier",
            "text": "Les problèmes ci-dessous sont classés en priorité selon les blocages ou anomalies observés. Les causes restent à vérifier sur la machine.",
        }
    if counts["warning"] > 0:
        return {
            "level": "warning",
            "label": "A surveiller",
            "title": "Points à vérifier en premier",
            "text": "La trace contient des alertes. Commencez par les contrôles proposés ci-dessous, puis consultez les exemples si nécessaire.",
        }
    return {
        "level": "ok",
        "label": "Rien de bloquant",
        "title": "Aucun incident significatif",
        "text": "Le rapport ne remonte pas d'anomalie prioritaire.",
    }


def _empty_camera_stats() -> dict[str, object]:
    return {
        "available": False,
        "total_boxes": 0,
        "chart": [],
        "reader_stats": [],
        "alerts": [],
        "note": "Donnees cameras indisponibles pour ce rapport.",
        "unknown": {'count': 0, 'total': 0, 'ratio': None, 'alert': False,
                    'buckets': {}, 'checks': [], 'causes': [], 'examples': []},
    }


def _sample_box_details(frame, belt, text):
    candidates = {
        'T4': [frame.box_on_T4], 'T5': frame.boxes_on_T5,
        'EA': [frame.box_in_EA], 'T3': [frame.box_on_T3],
        'IDENTIF': [frame.box_in_EA, frame.box_on_T3],
    }.get(belt, [])
    candidates = [box for box in candidates if box is not None]
    for pattern, attribute in ((r'\bIdA\s*[:=]?\s*(\d+)', 'id_alpha'),
                               (r'\b(?:idB|Nboite)\s*[:=]?\s*(\d+)', 'id_b')):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            candidates = [b for b in candidates if getattr(b, attribute) == int(match[1])]
    if len(candidates) != 1:
        return {}
    box = candidates[0]
    details = {'box': f'IdA:{box.id_alpha}' if box.id_alpha else f'idB:{box.id_b}' if box.id_b else '',
               'barcode': box.barcode or box.source_ref, 'source_ref': box.source_ref}
    expected = [box.bdd_width_mm, box.bdd_height_mm, box.bdd_length_mm]
    measured = [box.measured_t5_width_mm, box.measured_t5_height_mm,
                box.measured_t4_length_mm if box.measured_t4_line else 0]
    if all(v > 0 for v in expected) and (all(v > 0 for v in measured) or box.measurement_status == 'c9_error'):
        details.update(expected=expected, measured=measured, deltas=[m-e for m,e in zip(measured,expected)],
                       invalid=box.measurement_status == 'c9_error')
    return details


def _evidence_selection(group):
    """Retient les dix dernières preuves distinctes avant toute lecture de contexte."""
    if group['code'] == 'DemVidageComplet' and group['metrics'].get('daily'):
        lines = {sample['line'] for day in group['metrics']['daily']
                 for sample in day.get('examples', []) + day.get('pick_examples', [])}
    else:
        rows = group['metrics']['segments'] if group['code'] == 'diffT4' else group['incidents']
        lines = set()
        for row in rows:
            if (group['code'] in _STRUCTURED_PROOF_CODES | {'diffT4'} or is_base_code(group['code'])) and row.get('examples'):
                lines.update(sample['line'] for sample in row['examples'])
            else:
                lines.update(row.get('event_lines') or [row['last_line']])
                recovery = row.get('metrics', {}).get('last_recovery')
                if group['belt'] == 'T3' and group['code'] == '-43' and recovery:
                    lines.add(recovery['line'])
    ordered = sorted(lines, reverse=True)
    if group['code'] == BOX_LOOP:
        # Les boucles les plus longues d'abord : ce sont les boîtes à retirer.
        passages = {sample['line']: sample['passages'] for row in group['incidents'] for sample in row['examples']}
        ordered.sort(key=lambda line: -passages[line])
    if group['code'] == 'TURNTABLE_COMMAND':
        refused = {episode['first_line'] for row in group['incidents']
                   for episode in row['metrics'].get('episodes', []) if episode.get('outcome') == 'refused'}
        ordered.sort(key=lambda line: line not in refused)
    selected = ordered[:10]
    group['evidence_total'] = len(ordered)
    group['example_limit'] = 10
    return set(selected)


def _compact_evidence_payload(group):
    """Les analyses originales restent completes ; l'export porte les seuls exemples retenus."""
    examples = group['examples'] + group.get('pick_examples', [])
    selected = {sample.get('incident_line') for sample in examples}

    def metrics_summary(metrics):
        result = {key: value for key, value in metrics.items() if key not in {'episodes', 'segments', 'daily'}}
        if group['code'] == DIMENSIONS_REFUSED:
            result.pop('refusals', None)
        if group['code'] == 'CAMERA_CODE_MODE':
            result['readers'] = sorted({row['reader'] for row in metrics.get('episodes', [])})
        if 'daily' in metrics:
            result['daily'] = [{key: value for key, value in day.items()
                                if key not in {'examples', 'pick_examples'}} for day in metrics['daily']]
        return result

    group['metrics'] = metrics_summary(group['metrics'])
    group['incidents'] = [dict(row, metrics=metrics_summary(row['metrics']),
        event_lines=[sample['line'] for sample in examples if sample.get('incident_line') == row['first_line']],
        examples=[]) for row in group['incidents'] if row['first_line'] in selected]
    group['displayed_example_count'] = len(examples)
    group['omitted_example_count'] = max(0, group['evidence_total'] - len(examples))


def _prepare_robot_outcomes(outcomes, navigation, frames, radar, good, breakdown=None):
    if outcomes is None:
        return None
    outcomes = deepcopy({key: value for key, value in outcomes.items() if not key.startswith('_')})
    if good and breakdown and breakdown.get('version') == 1:
        confirmed = good['count'] + sum(breakdown.get('confirmed', {}).values())
        missing = max(0, confirmed - outcomes['picks'])
        outcomes['picks'] += missing
        outcomes['counts']['unmatched'] += missing
    examples = chain(outcomes['examples'].values(),
                     (family['examples'] for family in outcomes.get('unknown_followups', {}).values()),
                     (family['examples'] for groups in outcomes.get('destination_breakdowns', {}).values()
                      for family in groups.values()))
    samples = {sample['line']: sample for rows in examples for sample in rows}
    for index, sample in enumerate(samples.values()):
        line = sample['line']
        preview = navigation.for_sample({'line': line, 'id_alpha': sample['id_alpha']}, frames,
                                        box_example=True) if navigation is not None else None
        if preview is not None:
            sample.update(navigation_id=f'omega-example:{index}', box_navigation=preview)
        else:
            sample['navigation_id'] = f'source:{line}'
        sample['proof_navigation_id'] = f'source:{line}'
        if sample.get('alpha_proof'):
            sample['alpha_proof'][0]['navigation_id'] = sample['proof_navigation_id']
        if repass := sample.get('repass'):
            repass['navigation_id'] = f"source:{repass['line']}"
    proofs = list(outcomes['authorization_examples'])
    for threshold in outcomes['thresholds'].values():
        proofs.extend(threshold.get('proofs', []))
        proofs.extend(threshold.get('valid_proofs', []))
    for proof in proofs:
        if line := proof.get('alpha_line'):
            proof['navigation_id'] = f'source:{line}'
    repasses = outcomes.get('repasses', {})
    steps = [step for chain in repasses.get('chains', []) for step in chain['steps']]
    steps.extend(repasses.get('unknown_examples', []))
    for step in steps:
        for proof in step.get('alpha_proof', []):
            if line := proof.get('alpha_line'):
                proof['navigation_id'] = f'source:{line}'
    axes = (radar or {}).get('axes', [])
    axis = next((axis for axis in axes if axis['id'] == 'good_picks'), None)
    if axis is None:
        return outcomes
    metric = _confirmed_storage_metric(outcomes, good)
    if metric is not None:
        stored, total = metric['count'], metric['total']
        proportion = stored / total
        partial = outcomes['covered'] < outcomes['picks']
        axis.update(label='Rangements confirmés', display_lines=['Rangements', 'confirmés'],
                    value=proportion, rate=proportion, color=impact_color(None if partial else proportion),
                    numerator=stored, denominator=total, unit='rangements confirmés',
                    population='passages Alpha', explanation="Rangements confirmés par Oméga sur les étagères ou dans les goulottes.",
                    coverage='partial' if partial else 'observed', hide_rate=True)
    else:
        axes.remove(axis)
    return outcomes


def _host_refused(grouped, outcomes):
    """Suite des boîtes refusées par le HOST après leur prise, d'après les traces Oméga."""
    group = next((group for group in grouped if group['code'] == HOST_REFUSED), None)
    if group is None:
        return None
    boxes = refused_boxes(grouped)
    result = {'group_id': group['id'], 'count': int(group['occurrence_count'])}
    if outcomes and outcomes.get('covered'):
        followed = {box: category for box, category in outcomes.get('_alpha_destinations', ()) if box in boxes}
        result['destinations'] = dict(Counter(followed.values()))
        labels = (('stored', 'rangée par le robot malgré le refus', 'rangées par le robot malgré le refus'),
                  ('returned', 'déposée en zone de retour Alpha', 'déposées en zone de retour Alpha'),
                  ('omega_return', 'déposée en zone de retour Oméga', 'déposées en zone de retour Oméga'),
                  ('ejected', 'sortie vers un client', 'sorties vers un client'),
                  ('unknown', 'sans destination confirmée', 'sans destination confirmée'))
        found = [plural(result['destinations'][key], one, many) for key, one, many in labels
                 if result['destinations'].get(key)]
        if found:
            group['business_lines'].append(f"Suite dans Oméga : {', '.join(found)}.")
    return result


def _box_samples(value):
    """Exemples portant une boîte, à tout niveau des bilans."""
    if isinstance(value, dict):
        if 'line' in value and (value.get('id_alpha') or value.get('box')):
            yield value
            return
        value = value.values()
    elif not isinstance(value, (list, tuple)):
        return
    for item in value:
        yield from _box_samples(item)


def _confirmed_storage_metric(outcomes, good):
    if outcomes is None or not outcomes['covered']:
        return None
    total, stored = (good or {}).get('total'), outcomes['counts']['stored']
    if type(total) is int and total > 0 and 0 <= stored <= outcomes['picks'] <= total:
        return {'version': 3, 'count': stored, 'total': total}
    return None


def _alpha_pick_summary(qualified, before_pick):
    total = qualified['total']
    summary = dict(total=total, confirmed=None, without=None, uncovered=None)
    confirmed = qualified['count'] + qualified['withdrawn_outside']
    without = before_pick['count'] if before_pick['available'] else None
    uncovered = total - confirmed - (without or 0)
    if total > 0 and qualified['observed'] <= total and uncovered >= 0:
        summary.update(confirmed=confirmed if qualified['available'] or without == total else None,
                       without=without, uncovered=uncovered)
    return summary


def _prepare_alpha_passages(metadata, total, navigation, frames, radar, pick_sources):
    sources = metadata.get('sources') or ([metadata] if metadata.get('filepath') else [])
    if not sources:
        return None, None
    from Models.alpha_storage import qualify_alpha_picks

    result = qualify_alpha_picks(sources, total, pick_sources=pick_sources)
    before_pick = result.pop('before_robot_pick')
    for prefix, summary in (('alpha-qualified', result), ('alpha-before-pick', before_pick)):
        occurrences = chain(
            (row for groups in summary.get('details', {}).values() for group in groups.values()
             for row in group['occurrences']),
            (row for group in summary.get('camera_scenarios', {}).values() for row in group['occurrences']))
        for index, sample in enumerate(occurrences):
            for proof in (sample, *sample.get('proofs', [])):
                proof['source_label'] = (f"{proof['file']} · L.{proof['source_line']}" if len(sources) > 1
                                         else f"L.{proof['source_line']}")
                proof['navigation_id'] = f"source:{proof['line']}"
            if navigation is not None and (sample.get('id_alpha') or sample.get('id_b')):
                preview = navigation.for_sample(sample, frames, box_example=True)
                if preview is not None:
                    sample.update(navigation_id=f'{prefix}:{index}', box_navigation=preview)
    if pick_sources is not None:
        return None, before_pick
    result['pick_summary'] = _alpha_pick_summary(result, before_pick)
    if radar is not None:
        radar['axes'] = [axis for axis in radar.get('axes', []) if axis['id'] != 'good_picks']
    return result, before_pick


def build_report_payload(
    incidents: list[DiagnosticIncident],
    frames: list[MachineState] | None = None,
    source_name: str = '',
    trace_period=None,
    robot_outcomes=None,
    alpha_database=None,
) -> dict[str, object]:
    from Models.box_navigation import explicit_box_ids

    metadata = getattr(frames, 'source_metadata', {})
    incidents = normalize_summary_incidents(normalize_robot_incidents(incidents),
                                            len(metadata.get('sources', [])) or None)
    incidents = incidents + base_incidents(alpha_database, incidents)
    analysis = (frames.read_measurements() if hasattr(frames, 'read_measurements') else
                analyze_measurements(frames if frames is not None else []))
    camera_stats = (frames.read_camera_report() if hasattr(frames, 'read_camera_report') else
                    camera_report_stats(frames, measurement_analysis=analysis)
                    if frames is not None else _empty_camera_stats())
    unknown = dict(camera_stats.get('unknown', {}))
    unknown['examples'] = [dict(sample, id=f'unknown:{sample["line"]}', incident_line=0)
                           for sample in recent_proofs(unknown.get('examples', []), 10)]
    total_boxes = int(camera_stats.get("total_boxes") or 0)
    grouped = _group_incidents(incidents)
    axis_examples = dimension_findings(analysis)
    wanted = set()
    targets = {}
    inferred_boxes = set()
    reference_samples = {}
    reference_lists = {}
    for axis, sides in analysis['references'].items():
        reference_lists[axis] = {}
        for side, rows in sides.items():
            reference_lists[axis][side] = []
            for row in rows:
                ids = []
                representative_ids = []
                proofs = [('sample', s) for s in recent_proofs(row['samples'])]
                proofs += [('representative', s) for s in recent_proofs(row['samples'], 3)]
                for role, original in proofs:
                    key = f"measurement:{original['cycle']}:{original['line']}"
                    if role == 'sample':
                        ids.append(key)
                    if role == 'representative' and key not in representative_ids:
                        representative_ids.append(key)
                    if key not in reference_samples:
                        sample = dict(original, id=key)
                        reference_samples[key] = sample
                        for line in set(sample['sources'].values()) - {0}:
                            wanted.update(range(max(1, line - 2), line + 3))
                reference_lists[axis][side].append(dict({k:v for k,v in row.items() if k not in ('samples', 'representatives')},
                                                       sample_ids=list(dict.fromkeys(ids)), representative_ids=representative_ids,
                                                       navigation_sample_id=ids[0] if ids and side in ('under', 'over') else '',
                                                       display_primary=row['count'] * 10 >= row['total'] if side in ('under', 'over') else True))
    orientation_lists = {}
    for kind, rows in analysis.get('orientation_references', {}).items():
        orientation_lists[kind] = []
        for row in rows:
            ids = []
            for original in recent_proofs(row['samples']):
                key = f"orientation:{original['cycle']}:{original['display_frame_index']}"
                ids.append(key)
                reference_samples[key] = dict(original, id=key)
                for line in set(original['sources'].values()) - {0}:
                    wanted.update(range(max(1, line - 2), line + 3))
            orientation_lists[kind].append(dict({key: value for key, value in row.items() if key != 'samples'},
                sample_ids=ids, navigation_sample_id=ids[0]))
    for group in grouped:
        group['id'] = f"{group['code']}:{group['first_line']}:{group['belt']}"
        selected_lines = _evidence_selection(group) if group['code'] not in _DIMENSION_CODES else None
        prepared_lines = set()

        def selected(sample):
            line = sample['line']
            if line not in selected_lines or line in prepared_lines:
                return False
            prepared_lines.add(line)
            return True
        if group['code'] in _DIMENSION_CODES:
            current_axes = (group['code'] in {'T4_LENGTH', 'T5_WIDTH', 'T5_HEIGHT'} and all(
                row.get('measurement_stats', {}).get('axis_diagnostics_version', 1) >= 2
                for row in group['incidents']))
            examples = ([dict(sample) for sample in axis_examples.get(group['code'], [])] if current_axes else
                        [dict(sample) for sample in analysis['samples'] if sample['code'] == group['code']])
        elif group['code'] == 'DemVidageComplet' and group['metrics'].get('daily'):
            examples = []
            group['daily'] = []
            for day in group['metrics']['daily']:
                start = len(examples)
                examples.extend(dict(sample, box='', barcode='', detail=sample.get('detail', ''), incident_line=group['first_line'])
                                for sample in day['examples'] if selected(sample))
                group['daily'].append(dict({key: value for key, value in day.items() if key != 'examples'},
                                           example_start=start, example_count=len(examples) - start))
            group['pick_examples'] = [dict(proof, id=f"robot-pick:{proof['line']}", box=f"IdA:{proof['id_alpha']}",
                barcode='', detail='Prise confirmée par OMEGA:T5-DEL-PACK@Ok', incident_line=group['first_line'])
                for day in group['daily'] for proof in day.get('pick_examples', []) if selected(proof)]
            for day in group['daily']:
                day.pop('pick_examples', None)
            for proof in group['pick_examples']:
                proof['sources'] = {'confirmation robot': proof['line']}
                wanted.add(proof['line'])
            for incident in group['incidents']:
                incident['event_lines'] = [sample['line'] for sample in examples]
        elif group['code'] in {'C5_SIGNAL_ANOMALY'} | OBSERVATION_CODES:
            examples = []
            group['series'] = []
            for incident in group['incidents']:
                by_episode = {}
                for sample in incident['examples']:
                    if sample['line'] in selected_lines:
                        by_episode.setdefault(sample.get('episode'), []).append(sample)
                for number, episode in enumerate(incident['metrics'].get('episodes', []), 1):
                    start = len(examples)
                    proofs = [sample for sample in by_episode.get(number, []) if selected(sample)]
                    if not proofs:
                        continue
                    examples.extend(dict(sample, incident_line=incident['first_line']) for sample in proofs)
                    group['series'].append({key: episode[key] for key in (
                        'first_line', 'last_line', 'start_time_str', 'end_time_str')})
                    group['series'][-1].update(duration=_duration_label(episode['start_time'], episode['end_time']),
                        summary=episode['detail'], count=1, evidence_count=1,
                        example_start=start, example_count=len(examples) - start)
        else:
            examples = []
            group['series'] = []
            series_incidents = (group['metrics']['segments'] if group['code'] == 'diffT4'
                                else group['incidents'])
            for incident in sorted(series_incidents, key=lambda item: item['first_line']):
                if group['code'] == 'diffT4':
                    incident = dict(incident, duration=_duration_label(incident['start_time'], incident['end_time']))
                lines = list(dict.fromkeys(incident['event_lines'] or [incident['first_line']]))
                recovery = incident['metrics'].get('last_recovery') if group['belt'] == 'T3' and group['code'] == '-43' else None
                if recovery:
                    lines.append(recovery['line'])
                lines.sort()
                start = len(examples)
                evidence_count = len(lines)
                if (group['code'] in _STRUCTURED_PROOF_CODES or group['code'] == 'diffT4'
                        or is_base_code(group['code'])) and incident['examples']:
                    proofs = sorted(incident['examples'], key=lambda sample: sample['line'])
                    evidence_count = incident['count'] if group['code'] in _SIGNAL_CODES else len(proofs)
                    examples.extend(dict(sample, incident_line=incident['first_line']) for sample in proofs if selected(sample))
                else:
                    for line in lines:
                        if not selected({'line': line}):
                            continue
                        recovered = recovery and line == recovery['line']
                        examples.append({'line': line, 'time_str': recovery['time_str'] if recovered else incident['start_time_str'],
                                         'box': '', 'barcode': '',
                                         'detail': 'Reprise EA→T3 confirmée.' if recovered else incident['summary'],
                                         'incident_line': incident['first_line']})
                if len(examples) == start:
                    continue
                group['series'].append({key: incident[key] for key in (
                    'first_line', 'last_line', 'start_time_str', 'end_time_str', 'duration', 'summary', 'count')})
                group['series'][-1].update(example_start=start, example_count=len(examples) - start,
                                          evidence_count=evidence_count,
                                          distinct_events=group['code'] == 'DemVidageComplet')
                if group['code'] == 'diffT4':
                    group['series'][-1]['duration'] = 'période des observations, sans panne continue établie'
                # Le total reste complet ; seules les preuves exportees sont bornees.
                incident['event_lines'] = lines[:10]
                incident['examples'] = recent_proofs(incident['examples'], 10)
        group['examples'] = examples
        order_group_evidence(group)
        examples = group['examples']
        for index, sample in enumerate(examples):
            sample.update(id=f"{group['id']}:{index}", group_id=group['id'])
            if ('measured' not in sample and group['code'] not in _STRUCTURED_PROOF_CODES | {'DemVidageComplet'}
                    and not is_base_code(group['code'])):
                targets.setdefault(sample['line'], []).append((group['belt'], sample))
            wanted.update(range(max(1, sample['line'] - 2), sample['line'] + 3))
            for line in set(sample.get('sources', {}).values()) - {0}:
                wanted.update(range(max(1, line - 2), line + 3))
    for sample in unknown['examples']:
        wanted.update(range(max(1, sample['line'] - 2), sample['line'] + 3))
    robot_examples = {
        group: {reason: [dict(sample) for sample in recent_proofs(rows, 10)] for reason, rows in reasons.items()}
        for group, reasons in camera_stats.get('robot_pick_evidence', {}).items()
    }
    exclusions = {reason: [dict(row) for row in rows]
                  for reason, rows in analysis.get('excluded_examples', {}).items()}
    if 'excluded_examples' not in analysis:
        legacy_exclusions = {}
        for ida, idb, first, _last, reason, reference, *proof in analysis.get('excluded_cycles', []):
            legacy_exclusions.setdefault(reason, []).append(dict(
                line=proof[0] if proof else first, id_alpha=ida, id_b=idb, reference=reference))
        exclusions = {reason: recent_proofs(rows, 10) for reason, rows in legacy_exclusions.items()}
    for reason in ('orientation', 'orientation_uncertain'):
        exclusions[reason] = recent_proofs([
            dict(line=row['display_line'], id_alpha=row['id_alpha'], id_b=row['id_b'],
                 reference=row.get('current_reference', '')) for row in axis_examples.get('ORIENTATION', [])
            if row['orientation_state'] == reason and row['display_line'] > 0], 10)
    technical_families = {}
    families = analysis.get('technical_exclusion_families', {})
    if sum(family['count'] for family in families.values()) == analysis['summary']['excluded'].get('unknown', 0):
        technical_families = {
            label: dict(count=family['count'], examples=[dict(row) for row in family['examples']])
            for label, family in sorted(families.items(), key=lambda item: (-item[1]['count'], item[0]))}
    exclusion_samples = [sample for rows in exclusions.values() for sample in rows]
    exclusion_samples.extend(sample for family in technical_families.values() for sample in family['examples'])
    wanted.update(sample['line'] for sample in exclusion_samples)
    robot_samples = [sample for group in robot_examples.values() for rows in group.values() for sample in rows]
    for sample in robot_samples:
        wanted.add(sample['line'])
        wanted.update(sample.get('turntable_sources', {}).values())
        if sample.get('t5_line'):
            wanted.add(sample['t5_line'])
    raw = {}
    if frames is not None:
        selected_frames = frames.frames_for_lines(wanted) if hasattr(frames, 'frames_for_lines') else frames
        for frame in selected_frames:
            for line, text, *_ in frame.raw_lines:
                if line in wanted:
                    raw[line] = (text, frame.timestamp_str)
                    for belt, sample in targets.pop(line, []):
                        ids = explicit_box_ids(text)
                        if not ids and not explicit_box_ids(sample.get('box')) and not (
                                sample.get('id_alpha') or sample.get('id_b')):
                            inferred_boxes.add(id(sample))
                        sample.update(_sample_box_details(frame, belt, text))
                        sample.update(ids)
    for group in grouped:
        for sample in group.get('pick_examples', []):
            sample['context'] = [{'line': sample['line'], 'text': raw[sample['line']][0]}] if sample['line'] in raw else []
        for sample in group['examples']:
            sample['context'] = [{'line': n, 'text': raw[n][0]} for n in range(max(1, sample['line'] - 2), sample['line'] + 3) if n in raw]
            present = {row['line'] for row in sample['context']}
            sample['context'] += [{'line': n, 'text': raw[n][0]} for n in sorted(set(sample.get('sources', {}).values()) - present) if n in raw]
            if sample['line'] in raw:
                sample['time_str'] = raw[sample['line']][1]
        if group['code'] == BOX_LOOP:
            group['examples'].sort(key=lambda sample: -sample['passages'])
        group['representative_ids'] = [s['id'] for s in representative_samples(group['examples'], code=group['code'])]
        group['requires_regeneration'] = (group['code'] in _DIMENSION_CODES - {'ORIENTATION'} and any(
            row.get('measurement_stats', {}).get('axis_diagnostics_version', 1) < 2 for row in group['incidents']))
        group['measurement_stats'] = analysis['summary'] if group['code'] in _DIMENSION_CODES else {}
    for sample in reference_samples.values():
        lines = set(sample['sources'].values()) - {0}
        sample['context'] = [{'line': n, 'text': raw[n][0]} for n in sorted(lines) if n in raw]
        if sample['line'] in raw:
            sample['time_str'] = raw[sample['line']][1]
        sample['incident_line'] = next((g['first_line'] for g in grouped if g['code'] == sample['code']), 0)
    unknown_incident = next((g['first_line'] for g in grouped if g['code'] == 'UNKNOWN'), 0)
    for sample in unknown['examples']:
        sample['incident_line'] = unknown_incident
        sample['context'] = [{'line': n, 'text': raw[n][0]} for n in
                             range(max(1, sample['line'] - 2), sample['line'] + 3) if n in raw]
    all_samples = [sample for group in grouped for sample in group['examples']]
    all_samples += [sample for group in grouped for sample in group.get('pick_examples', [])]
    all_samples += list(reference_samples.values()) + unknown['examples']
    for sample in all_samples:
        for row in sample['context']:
            key = f'source:{row["line"]}'
            row['navigation_id'] = key
    navigation = frames.read_box_navigation() if hasattr(frames, 'read_box_navigation') else None
    for index, sample in enumerate(exclusion_samples):
        line = sample['line']
        if line not in raw:
            continue
        sample.update(navigation_id=f'source:{line}', time_str=raw[line][1])
        if hasattr(frames, 'source_location') and metadata.get('sources'):
            source = frames.source_location(line)
            sample['source_label'] = f"{source['name']} · L.{source['source_line']}"
        if navigation is not None and (sample.get('id_alpha') or sample.get('id_b')):
            preview = navigation.for_sample({key: sample.get(key) for key in ('line', 'id_alpha', 'id_b')}, frames)
            if preview is not None and preview['spans']:
                sample.update(navigation_id=f'exclusion-example:{index}', box_navigation=preview)
    if navigation is not None:
        for sample in all_samples:
            if id(sample) not in inferred_boxes:
                preview = navigation.for_sample(sample, frames)
                if preview is not None:
                    sample['box_navigation'] = preview
    for index, sample in enumerate(robot_samples):
        line = sample['line']
        t5_line = sample.pop('t5_line', None)
        if t5_line in raw:
            sample['t5_proof'] = {'line': t5_line, 'label': 'Code attribué sur T5',
                                  'time_str': raw[t5_line][1], 'navigation_id': f'source:{t5_line}'}
        if 'turntable_sources' in sample:
            sample['turntable_steps'] = [
                {'line': step, 'label': label, 'time_str': raw[step][1], 'navigation_id': f'source:{step}'}
                for label, step in sample.pop('turntable_sources').items() if step != line and step in raw
            ]
        if line in raw:
            sample.update(navigation_id=f'source:{line}', time_str=raw[line][1])
            if navigation is not None:
                preview = navigation.for_sample(sample, frames, box_example=True)
                if preview is not None:
                    sample.update(navigation_id=f'robot-example:{index}', box_navigation=preview)
    _apply_field_severity(grouped, total_boxes)
    grouped = order_impact(grouped)
    rises = enrich_groups(grouped, alpha_database)
    if alpha_database and alpha_database.get('covered'):
        camera_stats = enrich_cameras(camera_stats, alpha_database)
    counts = {
        "error": sum(1 for group in grouped if group.get("field_severity") == "error"),
        "warning": sum(1 for group in grouped if group.get("field_severity") == "warning"),
        "info": sum(1 for group in grouped if group.get("field_severity") == "info"),
        "raw_error": sum(1 for incident in incidents if incident.severity == "error"),
        "raw_warning": sum(1 for incident in incidents if incident.severity == "warning"),
        "raw_info": sum(1 for incident in incidents if incident.severity == "info"),
        "incidents": len(incidents),
        "types": len(grouped),
        "total_boxes": total_boxes,
        "analyzed_boxes": max(total_boxes, analysis['summary'].get('cycle_count', 0)),
    }
    period = trace_period or getattr(frames, 'trace_period', {}) or next((incident.metrics.get('trace', {}) for incident in incidents
                 if incident.code == 'DemVidageComplet' and incident.metrics.get('trace', {}).get('available')), {})
    source = {'name': source_name,
              'start': period['start'] if period.get('available') else 'Dates indisponibles',
              'end': period['end'] if period.get('available') else 'Rechargez la trace',
              'dates_available': bool(period.get('available')),
              'duration': period.get('duration') or (format_trace_duration(frames[-1].timestamp - frames[0].timestamp) if frames else '')}
    metadata = getattr(frames, 'source_metadata', {})
    if metadata.get('identity'):
        source['identity'] = metadata['identity']
    if metadata.get('sources'):
        source['files'] = [{'name': item['name'], 'start': item.get('start'), 'end': item.get('end')}
                           for item in metadata['sources']]
        source['identity'] = metadata.get('identity', {})
        source['gaps'] = period.get('gaps', [])
        for group in grouped:
            for series in group.get('series', []):
                location = frames.source_location(series['first_line'])
                series['source_name'] = location['name']
                series['source_first_line'] = location['source_line']
                series['source_last_line'] = frames.source_location(series['last_line'])['source_line']
        if source['gaps']:
            observed = format_trace_duration(period.get('observed_duration_seconds', 0))
            source['duration'] = f'{observed} observées · {len(source["gaps"])} interruption(s) de couverture'
        samples = list(reference_samples.values()) + unknown['examples']
        samples += [sample for group in grouped for sample in group['examples']]
        samples += [sample for group in grouped for sample in group.get('pick_examples', [])]
        for sample in samples:
            location = frames.source_location(sample['line'])
            sample['source_label'] = f"{location['name']} · L.{location['source_line']}"
            display = frames.source_location(sample.get('display_line') or sample['line'])
            sample['display_source_label'] = f"{display['name']} · L.{display['source_line']}"
            sample['source_labels'] = {}
            for axis, line in sample.get('sources', {}).items():
                item = frames.source_location(line)
                sample['source_labels'][axis] = f"{item['name']} · L.{item['source_line']}" if line else '—'
            sample['context'] = [row for row in sample.get('context', [])
                                 if frames.source_location(row['line']).get('segment') == location.get('segment')]
            for row in sample['context']:
                item = frames.source_location(row['line'])
                row['source_label'] = f"{item['name']} · L.{item['source_line']}"
        for sample in robot_samples:
            location = frames.source_location(sample['line'])
            sample['source_label'] = f"{location['name']} · L.{location['source_line']}"
            steps = sample.get('turntable_steps', [])
            if 't5_proof' in sample:
                steps = [*steps, sample['t5_proof']]
            for row in steps:
                item = frames.source_location(row['line'])
                row['source_label'] = f"{item['name']} · L.{item['source_line']}"
    priority = _priority_groups([group for group in grouped if group['code'] != 'ORIENTATION'])
    health_radar = build_health_radar(getattr(frames, 'health_observations', None), grouped,
                                     camera=camera_stats, measurements=analysis['summary'])
    pick_sources = None if robot_outcomes is None else robot_outcomes.get('_alpha_pick_sources', ())
    host_refused = _host_refused(grouped, robot_outcomes)
    robot_outcomes = _prepare_robot_outcomes(robot_outcomes, navigation, frames, health_radar,
                                             camera_stats.get('good_boxes'), camera_stats.get('robot_pick_breakdown'))
    confirmed_storage = _confirmed_storage_metric(robot_outcomes, camera_stats.get('good_boxes'))
    qualified_picks, before_pick = _prepare_alpha_passages(
        metadata, total_boxes, navigation, frames, health_radar, pick_sources)
    if qualified_picks is not None and unknown.get('total') == qualified_picks['total'] and 'count' in unknown:
        grouped_unknown = qualified_picks['reasons'].get('unknown_cb1_cb2', 0)
        if unknown['count'] != grouped_unknown:
            qualified_picks['camera_unknown_total'] = unknown['count']
    notes = box_notes(alpha_database, refused_boxes(grouped), lost_origins(grouped), looping_boxes(grouped))
    if notes:
        annotate(_box_samples([[group['examples'] for group in grouped], robot_examples, qualified_picks, before_pick,
                               robot_outcomes]), notes)
    for group in grouped:
        if group['code'] not in _DIMENSION_CODES:
            _compact_evidence_payload(group)
    return {
        "generated_at": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        **({'health_radar': health_radar} if health_radar is not None else {}),
        "source": source,
        "measurements": analysis['summary'],
        "measurement_references": reference_lists,
        "orientation_references": orientation_lists,
        "orientation_categories": list(ORIENTATION_CATEGORIES) if 'flat_rotation' in orientation_lists else [],
        "measurement_examples": list(reference_samples.values()),
        "measurement_exclusion_examples": {reason: rows for reason, rows in exclusions.items() if rows},
        **({'technical_exclusion_families': technical_families} if technical_families else {}),
        "counts": counts,
        "verdict": _verdict(counts),
        "groups": grouped,
        "priority": priority,
        "zones": _zone_summary(grouped),
        "camera": camera_stats,
        "unknown": unknown,
        "good_boxes": camera_stats.get('good_boxes'),
        "robot_pick_breakdown": camera_stats.get('robot_pick_breakdown'),
        **({'robot_pick_examples': robot_examples} if robot_examples else {}),
        **({'alpha_qualified_picks': qualified_picks} if qualified_picks is not None else {}),
        **({'before_robot_pick': before_pick} if before_pick is not None else {}),
        **({'robot_outcomes': robot_outcomes,
            'confirmed_storage': confirmed_storage}
           if robot_outcomes is not None else {}),
        **({'host_refused': host_refused} if host_refused else {}),
        **({'alpha_database': public_base(alpha_database, rises)} if alpha_database is not None else {}),
        "families": [
            {"id": "all", "label": _FAMILY_LABELS["all"]},
            {"id": "critical", "label": _FAMILY_LABELS["critical"]},
            {"id": "system", "label": _FAMILY_LABELS["system"]},
            {"id": "motors", "label": _FAMILY_LABELS["motors"]},
            {"id": "t2", "label": _FAMILY_LABELS["t2"]},
            {"id": "t4", "label": _FAMILY_LABELS["t4"]},
            {"id": "t5", "label": _FAMILY_LABELS["t5"]},
            {"id": "camera", "label": _FAMILY_LABELS["camera"]},
            {"id": "references", "label": _FAMILY_LABELS["references"]},
            {"id": "dimensions", "label": _FAMILY_LABELS["dimensions"]},
            {"id": "robot", "label": _FAMILY_LABELS["robot"]},
            {"id": "host", "label": _FAMILY_LABELS["host"]},
            {"id": "other", "label": _FAMILY_LABELS["other"]},
        ],
    }


def _copy_report_app_assets(output_dir: Path) -> bool:
    index_path = _REPORT_APP_BUILD_DIR / "index.html"
    next_dir = _REPORT_APP_BUILD_DIR / "_next"
    if not index_path.exists() or not next_dir.exists():
        return False
    target_next = output_dir / "_next"
    shutil.copytree(next_dir, target_next, dirs_exist_ok=True)
    return True


def _react_report_html(data_json: str) -> str | None:
    index_path = _REPORT_APP_BUILD_DIR / "index.html"
    if not index_path.exists():
        return None
    template = index_path.read_text(encoding="utf-8")
    data_json = data_json.replace('<', '\\u003c')
    data_script = (
        '<script id="trace-report-data">'
        f"window.__TRACE_REPORT_DATA__={json.dumps(data_json, ensure_ascii=False).replace('<', r'\u003c')};"
        "window.__TRACE_REPORT_DATA__=JSON.parse(window.__TRACE_REPORT_DATA__);"
        "</script>"
    )
    return template.replace("</head>", f"{data_script}</head>", 1)


def report_files_available(path: Path) -> bool:
    """Verifier le petit manifeste sans relire les preuves HTML/JSON."""
    path = Path(path)
    try:
        files = json.loads(path.with_suffix('.manifest.json').read_text(encoding='utf-8'))
        return bool(files) and all((path.parent / name).is_file() for name in files)
    except (OSError, ValueError, TypeError):
        return False


def write_diagnostic_report(
    incidents: list[DiagnosticIncident],
    output_dir: Path | None = None,
    frames: list[MachineState] | None = None,
    source_name: str = '',
    trace_period=None,
    robot_outcomes=None,
    alpha_database=None,
) -> Path:
    payload = build_report_payload(incidents, frames=frames, source_name=source_name,
                                   trace_period=trace_period, robot_outcomes=robot_outcomes,
                                   alpha_database=alpha_database)
    if output_dir is None:
        from Models.report_storage import pharmacy_directory
        output_dir = pharmacy_directory(reports_dir(), payload)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    # Un seul encodage compact sert au JSON et à la page ; l'indentation impose l'encodeur Python, bien plus lent.
    data_json = json.dumps(payload, ensure_ascii=False)
    base_stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    number = 0
    while True:
        stamp = base_stamp if number == 0 else f'{base_stamp}_{number}'
        data_path = output_dir / f"report_data_{stamp}.json"
        output_path = output_dir / f"diagnostic_report_{stamp}.html"
        if output_path.exists():
            number += 1
            continue
        try:
            with data_path.open('x', encoding='utf-8') as output:
                output.write(data_json)
            break
        except FileExistsError:
            number += 1
    html_text = _react_report_html(data_json) if _copy_report_app_assets(output_dir) else None
    if not html_text:
        html_text = build_diagnostic_report_html(incidents, frames=frames, payload=payload)
    output_path.write_text(html_text, encoding="utf-8")
    assets = re.findall(r'(?:src|href)=[\"\']([^\"\']*_next/[^\"\']+)[\"\']', html_text)
    files = [output_path.name, data_path.name] + [html.unescape(a).split('?', 1)[0].removeprefix('./') for a in assets]
    output_path.with_suffix('.manifest.json').write_text(json.dumps(list(dict.fromkeys(files))), encoding='utf-8')
    return output_path


def build_diagnostic_report_html(incidents, frames=None, payload=None, trace_period=None) -> str:
    payload = payload if payload is not None else build_report_payload(incidents, frames=frames, trace_period=trace_period)
    public = _REPORT_APP_DIR / 'public'
    script = (public / 'report-ui.js').read_text(encoding='utf-8')
    styles = (public / 'report-ui.css').read_text(encoding='utf-8')
    data = json.dumps(payload, ensure_ascii=False).replace('<', '\\u003c')
    return ('<!doctype html><html lang="fr"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Rapport diagnostic TraceAlphaViewer</title><style>' + styles +
            '</style></head><body><div id="report"></div><script>window.__TRACE_REPORT_DATA__=' +
            data + ';</script><script>' + script +
            '</script><script>TraceReport.mount(document.getElementById("report"),window.__TRACE_REPORT_DATA__);</script></body></html>')
