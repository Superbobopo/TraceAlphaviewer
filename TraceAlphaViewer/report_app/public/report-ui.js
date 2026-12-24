/* Affichage partage entre le rapport React et le secours HTML autonome. */
(function (scope) {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const number = (value,digits=1) => value == null ? '—' : Number(value).toLocaleString('fr-FR', {minimumFractionDigits:digits, maximumFractionDigits:digits});
  const signed = value => value == null ? '—' : `${value > 0 ? '+' : ''}${number(value)}`;
  const severity = group => group.field_severity || group.severity;
  const referenceRejection = code => ['REFERENCE_ABSENT','REFERENCE_NON_ALPHATISABLE'].includes(code);
  const structuredProof = code => referenceRejection(code) || ['C2_SIGNAL_ANOMALY','C3_SIGNAL_ANOMALY','C5_SIGNAL_ANOMALY','T5_DRIVE_SUSPECTED','diffT4','MOTOR_COMM','DP_MISSING','CAMERA_CODE_MODE','TURNTABLE_COMMAND'].includes(code);
  const criticalRobot = group => Number(group?.metrics?.day?.count||0)>=10;
  const severityLabel = group => ({error:'Critique',warning:'Alerte',info:'Info'}[severity(group)] || 'Info');
  const action = group => group.field_action || group.action || group.title;
  const colors = {length:'#A78BFA',width:'#14B8A6',height:'#FDE047'};
  const axisInfo = {length:{label:'Longueur',source:'T4/C6 · T4C',under:'Trop courtes',over:'Trop longues'},width:{label:'Largeur',source:'T5/C9',under:'Trop étroites',over:'Trop larges'},height:{label:'Hauteur',source:'T5/LzB',under:'Trop basses',over:'Trop hautes'}};
  const axisTolerance = (summary,name) => summary?.tolerances_mm?.[name] ?? summary?.axes?.[name]?.tolerance_mm ?? summary?.tolerance_mm ?? 3;
  const thresholdText = summary => `Seuils d’alerte (écart absolu) : longueur > ${axisTolerance(summary,'length')} mm · largeur > ${axisTolerance(summary,'width')} mm · hauteur > ${axisTolerance(summary,'height')} mm.`;
  const isPrimary = row => row.display_primary ?? (row.total>0 && row.count*10>=row.total);
  const primaryRows = (data,axis,side) => (data?.measurement_references?.[axis]?.[side]||[]).filter(isPrimary);
  const displayExtreme = (data,axis,side) => {const rows=primaryRows(data,axis,side);return rows.length?extreme(rows[0].worst):data?.measurements?.axes?.[axis]?.anomalies?.[side+'_count']?'Aucun produit à 10 %':'Aucune';};
  const fullMeasurement = sample => Number.isInteger(sample.display_frame_index) && sample.display_frame_index>=0 && sample.display_line>0 && ['length','width','height'].every(axis=>sample.sources?.[axis]>0) && sample.measured?.length===3 && sample.measured.every(value=>value>0) && sample.expected?.length===3 && sample.expected.every(value=>value>0);
  const list = values => `<ul>${(values || []).map(value => `<li>${esc(value)}</li>`).join('')}</ul>`;
  const exclusionLabels = {orientation:'orientations probables',orientation_uncertain:'orientations indécidables',camera_unconfirmed:'identifications caméra non confirmées',invalid:'mesures invalides',incomplete:'mesures incomplètes',reference_absent:'références BdD absentes',ambiguous:'identités ambiguës',unknown:'UNKNOWN sans produit identifié',identity_unconfirmed:'identifications non confirmées',reference_conflict:'références contradictoires',t4c_absent:'longueur T4C absente'};
  const measurementReasons = {
    unknown:['Référence technique ou absente sur T5','Sur T5, la boîte a un code technique, un code UNKNOWN ou aucun code.'],
    identity_unconfirmed:['Identité du produit à confirmer','Les traces ne relient pas la boîte à une fiche produit avec certitude.'],
    camera_unconfirmed:['Lecture caméra à confirmer','Aucune lecture CB1 ou CB2 ne confirme le produit associé à la boîte.'],
    reference_conflict:['Références contradictoires','Deux codes produit différents sont associés à la même boîte.'],
    incomplete:['Mesure incomplète','La largeur ou la hauteur manque sur T5.'],
    t4c_absent:['Longueur T4C absente','La longueur T4C manque ou vaut zéro.'],
    invalid:['Mesure invalide','Le contrôle C9 signale une largeur T5 invalide.'],
    reference_absent:['Dimensions de référence indisponibles','La base produits ne fournit pas les trois dimensions pour ce cycle.'],
    ambiguous:['Identité ambiguë','Plusieurs boîtes peuvent correspondre au même identifiant.'],
    orientation:['Orientation probable','Les mesures correspondent mieux à la boîte tournée.'],
    orientation_uncertain:['Orientation indécidable','Plusieurs orientations correspondent aussi bien aux mesures.'],
  };
  const t5Suffixes = {
    t5_short_length:['LgMin','Longueur au seuil minimum ou en dessous','Alpha a journalisé « longueur <= min ».'],
    t5_missing_lot:['MqL','Code lot manquant','Alpha a journalisé « manque CodeLot ».'],
    t5_inconsistent_dimensions:['Dinh','Dimensions incohérentes','Alpha a signalé un échec du contrôle de cohérence des dimensions.'],
    laser_check:['Lz','Contrôle laser non validé','Alpha signale que la boîte n’était pas sous le laser.'],
    dimension_rejection:['HDim','Boîte trop large ou trop haute','Alpha signale que la largeur ou la hauteur dépasse sa limite.'],
    missing_expiration:['MqDP','Péremption manquante','Alpha a signalé une date de péremption manquante.'],
    t5_repeat_unknown:['RP','Passages répétés d’une boîte non identifiée','La trace signale plusieurs passages avec les mêmes dimensions.'],
  };
  const robotReasons = {
    non_alphatisable:['Référence non alphatisable','Le code a été lu et l’Alpha a signalé que le produit était exclu du traitement automatique.'],
    creation_refused:['Référence absente, création refusée','Le code a été lu, mais la référence manque dans les tables consultées par l’Alpha.'],
    creation_not_observed:['Création sur T5 non retrouvée','Le passage est visible, mais aucune création de boîte sur T5 ne peut lui être rattachée dans la trace.'],
    unknown_cb1_cb2:['UNKNOWN après CB1 + CB2','L’échec d’identification est attribué aux deux lecteurs. Ce passage figure aussi dans le bandeau caméras.'],
    unknown_cb2:['UNKNOWN attribué à CB2 seul','La trace rattache l’UNKNOWN au deuxième lecteur uniquement.'],
    unknown_t3_recovery:['UNKNOWN CB2 après récupération sur T3','L’Alpha relève un écart de pesée à vide, ajoute une boîte virtuelle sur T3, puis CB2 lance une lecture et obtient zéro code.'],
    unknown_cb1:['UNKNOWN attribué à CB1 seul','La trace rattache l’UNKNOWN au premier lecteur uniquement.'],
    unknown_product:['Boîte créée en UNKNOWN','L’Alpha a créé la boîte sous une référence inconnue sur T5. La trace ne permet pas de rattacher cet UNKNOWN à un lecteur.'],
    unknown_after_creation:['CIP remplacé sur T5','Alpha a attribué son propre code à la boîte. Le motif du remplacement reste indéterminé.'],
    removed:['Évacuation ou suppression journalisée','Une ligne de suppression individuelle a été rattachée au cycle.'],
    out_of_tolerance:['Écart calculé · ancienne méthode','Ce motif vient du seuil de l’ancien rapport. Régénérez le rapport pour appliquer la validation Alpha.'],
    ...Object.fromEntries(Object.entries(t5Suffixes).map(([key,[,label,description]])=>
      [key,[label,description]])),
    missing_expiration:['Péremption manquante','Alpha a signalé une date de péremption manquante.'],
    ...measurementReasons,
    turntable_missing:['Inversion longueur / largeur · aucune rotation retrouvée','La prise est confirmée, mais aucune commande de quart de tour ne peut être reliée à cette boîte. Son rangement reste non confirmé.'],
    turntable_unconfirmed:['Inversion longueur / largeur · rotation non confirmée','La commande apparaît après la prise. Sa réponse, la confirmation moteur ou le lien avec cette boîte reste incertain.'],
    turntable_refused:['Inversion longueur / largeur · erreur après la prise','La trace indique un refus de commande, une erreur du moteur du plateau ou un refus de rangement pour cette prise.'],
    pick_before_measure:['Prise confirmée avant la dernière preuve de mesure','La confirmation robot précède la dernière preuve nécessaire au compteur de bonnes prises.'],
    t5_validation_missing:['Validation T5 non retrouvée','La trace ne contient pas de validation T5 sous le CIP pour ce cycle.'],
    undetermined:['Motif non établi dans la trace','Les preuves disponibles ne permettent pas d’attribuer un motif précis à ce passage.'],
  };
  const robotFamilies = [
    ['camera','Caméras et identification',['unknown_cb1_cb2','unknown_cb2','unknown_cb1','unknown_t3_recovery','unknown_product','unknown','t5_repeat_unknown','identity_unconfirmed','camera_unconfirmed']],
    ['t5','Dimensions et contrôles T5',['t5_inconsistent_dimensions','t5_short_length','dimension_rejection','laser_check','invalid','unknown_after_creation']],
    ['product','Produit et traçabilité',['creation_refused','non_alphatisable','reference_conflict','t5_missing_lot','missing_expiration']],
    ['robot','Parcours et plateau',['creation_not_observed','removed','turntable_missing','turntable_unconfirmed','turntable_refused','pick_before_measure']],
    ['proof','Preuves insuffisantes',[]],
  ];
  const robotFamilyByReason = new Map(robotFamilies.flatMap(([key,,reasons])=>reasons.map(reason=>[reason,key])));
  const hasRepeatedOffsets = axis => Object.values(axis.recurrence || {}).some(item => item.cluster?.similar);
  function recurrenceEntries(axis) {
    return ['under','over'].map(side=>{
      const item=axis.recurrence?.[side],cluster=item?.cluster,frequent=item?.frequencies?.[0];
      if(!frequent)return null;
      const sign=side==='under'?'en moins':'en trop';
      const text=cluster?`${cluster.bad_count} boîtes en défaut autour de ${signed(cluster.center)} mm ${sign} (±1 mm). ${cluster.similar?`Répétition sur ${cluster.repeated_references} produit(s).`:'Répétition par produit non confirmée.'}${cluster.limited?' Effectif limité.':''}`:`Écart le plus fréquent ${sign} : ${signed(frequent.delta)} mm, ${frequent.count} boîte(s). Répétition par produit non confirmée.`;
      return {side,count:cluster?.bad_count??item.count,text};
    }).filter(Boolean);
  }
  const recurrenceBrief = axis => recurrenceEntries(axis).map(item=>item.text);
  function recurrenceHtml(axis) {
    const brief=recurrenceBrief(axis);if(!brief.length)return '';
    return `<div class='recurrence'><strong>${hasRepeatedOffsets(axis)?'Répétition observée':'Écarts observés'}</strong>${brief.map(text=>`<p>${esc(text)}</p>`).join('')}</div>`;
  }
  function groupRecurrenceHtml(group) {
    const names={T4_LENGTH:['length'],T5_WIDTH:['width'],T5_HEIGHT:['height'],GLOBAL:['length','width','height']}[group.code]||[];
    const rows=names.flatMap(name=>{const axis=group.measurement_stats?.axes?.[name];return axis?recurrenceEntries(axis).map(item=>({...item,name})):[];});
    rows.sort((a,b)=>b.count-a.count||['length','width','height'].indexOf(a.name)-['length','width','height'].indexOf(b.name)||['under','over'].indexOf(a.side)-['under','over'].indexOf(b.side));
    return rows.length?`<div class='trace-measurement-summary'><p class='muted'>Observations sur toutes les boîtes comparables de la trace.</p>${rows.map(item=>`<p class='group-recurrence'><strong>${axisInfo[item.name].label}</strong> · ${esc(item.text)}</p>`).join('')}</div>`:'';
  }
  function distributionHtml(axis,name,expanded=false) {
    const rows=axis.frequencies || [];
    if(!rows.length)return '';
    const visible=expanded?rows:rows.slice(0,5),limited=rows.length>5;
    const share=visible.reduce((sum,row)=>sum+row.percent,0);
    return `<div class='distribution' data-distribution='${name}'><h4>Répartition de toutes les mesures comparables</h4><p class="muted">Les mesures conformes sont incluses. Chaque boîte est comptée une fois.</p>${limited?`<p class='distribution-caption'>${expanded?`${rows.length} écarts observés · liste complète`:`Les 5 écarts les plus fréquents · ${number(share)} % des boîtes comparables`}</p>`:''}<div class="table-wrap"><table id='distribution-${name}' class="measurement-distribution"><thead><tr><th>Écart signé</th><th>Boîtes</th><th>Part des comparables</th></tr></thead><tbody>${visible.map(row=>`<tr><td>${signed(row.delta)} mm</td><td>${row.count}</td><td>${number(row.percent)} %</td></tr>`).join('')}</tbody></table></div>${limited?`<button class='distribution-toggle' data-distribution-axis='${name}' aria-expanded='${expanded}' aria-controls='distribution-${name}'>${expanded?'Réduire la liste':`Afficher toute la répartition (${rows.length} écarts)`}<svg aria-hidden='true' viewBox='0 0 16 16' width='16' height='16' fill='none' stroke='currentColor' stroke-width='1.6'><path d='${expanded?'M4 10l4-4 4 4':'M4 6l4 4 4-4'}'/></svg></button>`:''}</div>`;
  }
  function observationText(row) {
    const expected=row.expected || [];
    const values=`BdD ${expected[2]} × ${expected[0]} × ${expected[1]} mm (longueur × largeur × hauteur) : ${row.total} mesures, plage ${signed(row.min_signed)} à ${signed(row.max_signed)} mm.`;
    const nearby=row.center==null?'':` ${row.close_count}/${row.total} (${number(row.close_percent)} %) à ±1 mm autour de ${signed(row.center)} mm.`;
    const conclusion=row.repeated?' Écarts proches sur ce produit.':row.total===1?' Une seule mesure : la répétition n’est pas confirmée.':'';
    const spread=row.dispersed?` Dispersion observée sur ce produit : la fenêtre de 2 mm la plus fournie contient ${row.window_count}/${row.total} mesures (${number(row.window_percent)} %).`:'';
    return values+nearby+conclusion+spread+(row.limited?' Effectif limité.':'');
  }
  function productObservationHtml(row,state,axis) {
    const observations=row?.observations||[];if(!observations.length)return '';
    const representatives=(row.representative_ids||[]).map(id=>state.measurementExamples.get(id)).filter(Boolean);
    return `<details class='product-observations' data-open='product-${axis}-${esc(row.barcode)}'><summary>Répétitions et variantes de ce produit</summary>${observations.length>1?'<p class=variant-note>Plusieurs dimensions BdD : les variantes sont analysées séparément.</p>':''}${observations.map(item=>`<p>${esc(observationText(item))}</p>`).join('')}${representatives.length?`<details class='comparison-examples'><summary>Dernières occurrences, avec les conformes voisines selon le filtre</summary>${representatives.map(sample=>sampleHtml(sample,state.connected,axis,state.tolerances)).join('')}</details>`:''}</details>`;
  }
  function direction(name, value) {
    if (!value) return 'Sans biais moyen';
    const labels = {length:['trop court','trop long'],width:['trop étroit','trop large'],height:['trop bas','trop haut']};
    return `${number(Math.abs(value))} mm ${labels[name][value > 0 ? 1 : 0]}`;
  }
  function exclusionsHtml(summary,data,open) {
    const entries=Object.entries(summary.excluded||{}).filter(([,count])=>count).sort((a,b)=>b[1]-a[1]);
    const denominator=summary.comparable_count>0
      ? `Les taux du bilan portent sur ${integer(summary.comparable_count)} boîtes comparables sur T5.`
      : 'Aucune boîte comparable dans cette trace.';
    return `<details class='measurement-exclusions' data-open='measure-excluded' ${open.has('measure-excluded')?'open':''}>
      <summary class='report-disclosure'><strong>Boîtes non comparées</strong><b>${integer(summary.excluded_count)}</b></summary>
      <div class='exclusions-content'><p class='report-note'>${denominator}</p>
      <div class='report-reason-list'>${entries.map(([reason,count])=>{
        const [label,detail]=measurementReasons[reason]||[exclusionLabels[reason]||'Comparaison indisponible',''];
        const key='exclusion-'+reason;
        return `<details name='measurement-reasons' class='report-reason' data-open='${esc(key)}' ${open.has(key)?'open':''}>
          <summary class='report-disclosure'><strong>${esc(label)}</strong><b>${integer(count)}</b></summary>
          <div class='report-reason-content'><p>${esc(detail)}</p>${reason==='unknown'&&data.technical_exclusion_families?
            technicalExclusionFamiliesHtml(data.technical_exclusion_families,open):
            robotOccurrences(data.measurement_exclusion_examples?.[reason]||[])}</div></details>`;
      }).join('')||(summary.excluded_count===0?'<p>Aucune boîte exclue.</p>':'<p>Détail indisponible dans ce rapport.</p>')}</div></div></details>`;
  }
  function technicalExclusionFamiliesHtml(families,open) {
    return Object.entries(families).map(([label,family])=>{
      const key='technical-exclusion-'+label;
      return `<details class='report-reason' data-open='${esc(key)}' ${open.has(key)?'open':''}>
        <summary class='report-disclosure'><strong>${esc(label)}</strong><b>${integer(family.count)}</b></summary>
        <div class='report-reason-content'>${robotOccurrences(family.examples,'Exemples récents')}</div></details>`;
    }).join('');
  }
  function measurementHtml(summary,data,state) {
    const axes=['length','width','height'].filter(name=>summary?.axes?.[name]);if(!axes.length)return '<p>Aucune analyse de mesure disponible.</p>';
    const coverage = Number.isInteger(summary.cycle_count)&&Number.isInteger(summary.comparable_count)&&Number.isInteger(summary.excluded_count)
      ? `${integer(summary.comparable_count)} boîtes comparables sur ${integer(summary.cycle_count)} cycles observés sur T5.`
      : 'Total des cycles T5 indisponible pour cette version du rapport.';
    return `<div class='measurement-intro'><p>${esc(globalMeasurementText(summary))}</p><p class='muted'>${esc(coverage)}</p><p class='muted'>${data.unknown?.total>0?`Le bandeau caméras compte les passages (${integer(data.unknown.total)}). Ce bilan compte les cycles observés sur T5.`:'Ce bilan compte les cycles observés sur T5.'}</p><p class='muted'>${esc(thresholdText(summary))}</p></div><div class='axis-grid'>${axes.map(name=>{
      const axis=summary.axes[name],bad=axis.anomalies,info=axisInfo[name];
      return `<article class='axis' data-axis='${name}' style='--axis:${colors[name]}'><div class='axis-heading'><h3>${info.label}</h3><span class='muted'>${info.source}</span></div><p class='axis-count'>${axis.all.count?`<strong>${bad.count}</strong> boîtes hors tolérance`:'Comparaison indisponible'}</p><p class='muted'>${axis.all.count?`sur ${axis.all.count} comparables · ${number(axis.all.outside_percent)} %`:'Aucune boîte comparable'}</p><p class='axis-threshold'><strong>À vérifier : écart > ${axisTolerance(summary,name)} mm</strong> en valeur absolue.</p><div class='measure-directions'>${['under','over'].map(side=>`<button data-measure-axis='${name}' data-measure-side='${side}' ${bad[side+'_count']?'':'disabled'}><span>${info[side]} · ${bad[side+'_count']}</span><small>Écart marquant (produits ≥ 10 %) : ${displayExtreme(data,name,side)}</small></button>`).join('')}</div><p class='muted'>Produits concernés : ${bad.references} sur ${axis.all.references} produits distincts comparables.</p>${recurrenceHtml(axis)}${distributionHtml(axis,name,state.distributions.has(name))}</article>`;
    }).join('')}</div>${referenceHtml(data,state)}${exclusionsHtml(summary,data,state.open)}`;
  }
  function referenceHtml(data,state) {
    const selected=state.measurementSelection;if(!selected)return '';
    const {axis,side,barcode,page}=selected,info=axisInfo[axis],grouped=side.endsWith('_group');
    const allRows=data.measurement_references?.[axis]?.[side]||[],row=allRows.find(item=>item.barcode===barcode);
    const rows=grouped?allRows:allRows.filter(isPrimary),rare=grouped?[]:allRows.filter(item=>!isPrimary(item));
    const items=barcode?(row?.sample_ids||[]).map(id=>state.measurementExamples.get(id)).filter(Boolean):rows;
    const visible=items.slice(page*25,(page+1)*25),rarePage=selected.rarePage||0;
    const center=data.measurements.axes[axis].recurrence?.[side.replace('_group','')]?.cluster?.center;
    const title=`${info.label} · ${grouped?`Écarts proches de ${signed(center)} mm`:info[side]}`;
    const table=values=>`<div class='table-wrap'><table><thead><tr><th>Produit / référence</th><th>Boîtes concernées</th><th>Pire écart</th></tr></thead><tbody>${values.map(item=>`<tr><td><strong>${esc(item.name||'Produit identifié')}</strong><br><button class='reference-link' data-measure-barcode='${esc(item.barcode)}'>${esc(item.barcode)}</button>${item.variant_count>1?'<p class=variant-note>Plusieurs variantes BdD</p>':''}</td><td>${item.count} sur ${item.total}<br><span class='muted'>${number(item.percent)} % des comparables de ce produit</span></td><td><strong>${signed(item.worst)} mm</strong></td></tr>`).join('')}</tbody></table></div>`;
    const rareHtml=!barcode&&rare.length?`<details class='rare-products' data-open='rare-${axis}-${side}'><summary>Cas rares (&lt; 10 %) · ${rare.length} produits</summary><p class='muted'>Ces défauts restent inclus dans tous les calculs. Le seuil de 10 % porte sur les boîtes comparables de chaque produit, pour ce côté.</p>${table(rare.slice(rarePage*25,(rarePage+1)*25))}<div class='pagination'><button class='small' data-measure-rare-page='${rarePage-1}' ${rarePage===0?'disabled':''}>Précédents</button><span>Page ${rarePage+1}/${Math.ceil(rare.length/25)} · ${rare.length} produits rares</span><button class='small' data-measure-rare-page='${rarePage+1}' ${(rarePage+1)*25>=rare.length?'disabled':''}>Suivants</button></div></details>`:'';
    return `<section class='measurement-reference-list' aria-label='Détail des mesures'><h3>${esc(title)}</h3><p class='muted'>${grouped?'Les mesures conformes voisines sont incluses.':`Liste principale : au moins 10 % de défauts de ce côté par produit. ${rows.length} produits retenus ; ${rare.length} produits dans les cas rares. Les totaux et distributions incluent tous les défauts.`}</p>${barcode?`<div class='product-heading'><div><h4>${esc(row?.name||'Produit identifié')}</h4><p class='muted'>Référence ${esc(barcode)}</p></div><button class='small' data-measure-back>Retour aux références</button></div><h4>${grouped?'Toutes les mesures comparables de ce produit':'Boîtes hors tolérance de ce côté'}</h4>`:''}${!items.length?`<p>${barcode||grouped?'Aucune boîte concernée.':'Aucun produit n’atteint 10 % de défauts de ce côté. Consulter les cas rares.'}</p>`:barcode?`<div class='reference-proofs'>${visible.map(sample=>sampleHtml(sample,state.connected,axis,state.tolerances)).join('')}</div>${productObservationHtml(row,state,axis)}`:table(visible)}<div class='pagination'><button class='small' data-measure-page='${page-1}' ${page===0?'disabled':''}>Précédents</button><span>Page ${page+1}/${Math.max(1,Math.ceil(items.length/25))} · ${items.length} ${barcode?'boîtes':'produits'}</span><button class='small' data-measure-page='${page+1}' ${(page+1)*25>=items.length?'disabled':''}>Suivants</button><button class='small' data-measure-close>Fermer la liste</button></div>${rareHtml}</section>`;
  }
  const extreme = value => value == null ? 'Aucune' : `${signed(value)} mm`;
  const measurementCounts = axis => axis.all.count ? `Bonnes mesures : ${axis.all.within_count}/${axis.all.count} (${number(axis.all.within_percent)} %) · Mauvaises mesures : ${axis.all.outside_count}/${axis.all.count} (${number(axis.all.outside_percent)} %)` : 'Aucune mesure comparable pour cet axe.';
  const measurementTotal = (summary,passages) => [
    passages>0?`${integer(passages)} passage${passages===1?'':'s'} Alpha observé${passages===1?'':'s'}.`:'',
    `${integer(summary.cycle_count)} cycles de boîtes analysés sur T5 = ${integer(summary.comparable_count)} comparables + ${integer(summary.excluded_count)} exclus.`
  ].filter(Boolean).join(' ');
  const globalMeasurementText = summary => !summary.global?.count ? 'Aucune boîte ne réunit les conditions de comparaison. Consulter les boîtes non comparées.' : summary.global.outside_count ? `${summary.global.outside_count} boîtes hors tolérance sur ${summary.global.count} comparables (${number(summary.global.outside_percent)} %). Une boîte en défaut sur plusieurs dimensions compte une seule fois.` : `Les ${summary.global.count} boîtes comparables sont conformes sur les trois dimensions.`;
  function orientationMatchesHtml(sample) {
    if(sample.code!=='ORIENTATION')return '';
    const uncertain=sample.orientation_state==='orientation_uncertain';
    return `<div class='orientation-explanation'><p><strong>${uncertain?'Orientation indécidable':'Orientation probable d’après les dimensions'}</strong> · ${uncertain?'La présentation normale et une autre orientation obtiennent le même score.':'Une autre orientation explique mieux les mesures que la présentation normale.'} Le sens physique reste à vérifier.</p>${sample.orientation_matches?.length?`<h4>${uncertain?'Présentations à égalité':'Présentations expliquant le mieux les mesures'}</h4><div class='table-wrap'><table class='orientation-matches'><thead><tr><th>Longueur</th><th>Largeur</th><th>Hauteur</th><th>Écart cumulé</th></tr></thead><tbody>${sample.orientation_matches.map(match=>`<tr><td>${match.dimensions[2]} mm</td><td>${match.dimensions[0]} mm</td><td>${match.dimensions[1]} mm</td><td>${match.error_mm} mm</td></tr>`).join('')}</tbody></table></div><p class='muted'>Écart cumulé : somme des différences absolues entre les trois mesures et cette permutation BdD. Ce score ne certifie pas l’orientation physique.</p>`:''}</div>`;
  }
  const integer = value => Number(value||0).toLocaleString('fr-FR');
  function unknownCounter(unknown,camera=false) {
    if(!unknown || !('total' in unknown))return '';
    const count=Number(unknown.count),total=Number(unknown.total);
    const available=Number.isFinite(count)&&count>=0&&Number.isFinite(total)&&total>0;
    const tone=!available?'is-neutral':count*100<total*8?'is-good':count*100<=total*12?'is-warning':'is-bad';
    if(camera)return `<span class='unknown-counter camera-unknown-counter ${tone}'><span class='unknown-caption' title='UNKNOWN final après CB1 et CB2'>UNKNOWN</span><span class='camera-unknown-values'>${available?
      `<strong>${integer(count)} / ${integer(total)}</strong><span class='unknown-percent'>${number(100*count/total)} %</span>`:
      '<span>Indisponible</span>'}</span></span>`;
    return `<div class='unknown-counter ${tone}${camera?' camera-unknown-counter':''}' role='group' aria-label='UNKNOWN final après CB1 et CB2${available?`, ${integer(count)} sur ${integer(total)}`:''}'><span class='unknown-caption'>${camera?'UNKNOWN':'Unknown'}</span><div class='counter-value'>${available?`<strong class='unknown-values'>${integer(count)}<small class='counter-denominator'>${camera?' sur ':' / '}${integer(total)}</small></strong><span class='unknown-percent'>${number(100*count/total)} %</span>`:"<span class='unknown-percent'>Indisponible</span>"}</div></div>`;
  }
  const goodBoxLabel = 'Bonnes boîtes prises par le robot';
  const unavailableStorage={version:3,available:false};
  function goodBoxValues(metric) {
    if(![1,2,3].includes(metric?.version))return {status:'Régénérer le rapport'};
    if(metric.available===false)return {status:'Indisponible'};
    if(!Number.isInteger(metric.count)||!Number.isInteger(metric.total)||
        metric.total<=0||metric.count<0||metric.count>metric.total)return {status:'Indisponible'};
    return {ratio:`${integer(metric.count)} / ${integer(metric.total)}`,status:number(100*metric.count/metric.total)+' %'};
  }
  function alphaPickMetric(summary,key) {
    return {version:3,count:summary[key],total:summary.total};
  }
  function passageCounter(metric,label,{sharedTotal=false,compact=false,href='',variant='good-box-counter'}={}) {
    const {ratio,status}=goodBoxValues(metric);
    const value=sharedTotal&&ratio?integer(metric.count):compact&&ratio?
      `${integer(metric.count)}<small class='counter-denominator'> / ${integer(metric.total)}</small>`:ratio;
    const content=`<span class='unknown-caption'>${esc(label)}</span><div class='counter-value'>${value?`<strong class='unknown-values'>${value}</strong>`:''}<span class='unknown-percent'>${status}</span></div>`;
    const name=variant==='no-pick-counter'?`${label}, sans prise confirmée`:label;
    const description=[name,ratio?`${ratio} passages`:null,status].filter(Boolean).join(', ');
    const classes=`passage-counter ${variant}`;
    return href?`<a class='${classes}' href='${href}' aria-label='${esc(description)}. Voir le détail'>${content}<span class='counter-link' aria-hidden='true'>↘</span></a>`:
      `<div class='${classes}'>${content}</div>`;
  }
  function robotOccurrence(sample,qualification) {
    const id = sample.id_alpha ? `IdA ${sample.id_alpha}` : sample.id_b ? `IdB ${sample.id_b}` : 'Passage';
    const reference = sample.final_reference
      ? [sample.original_cip ? `CIP ${sample.original_cip}` : sample.original_cip===undefined ? sample.reference : '',
         sample.final_reference].filter(Boolean).join(' → ')
      : sample.reference;
    const cubeStop = {N:'CubeStop absent',Y:'CubeStop présent'}[sample.cube_stop] || 'Configuration CubeStop inconnue';
    const recovery = sample.weight_delta_g
      ? `<small>Écart de poids ${esc(String(sample.weight_delta_g).replace('.',','))} g · ${esc(cubeStop)}</small>` : '';
    const repeat = sample.repeat_unknown ? `<small>Repasses signalées${sample.repeat_threshold?` · seuil journalisé ${esc(sample.repeat_threshold)}`:''}</small>` : '';
    const control=t5Suffixes[sample.t5_reason];
    const t5=control&&!(sample.t5_reason==='t5_repeat_unknown'&&repeat)?`<small>T5 · ${esc(control[1])}</small>`:'';
    const context=qualification?`<small>${esc(qualification)}</small>`:'';
    const content = `<time>${esc(sample.time_str||'')}</time><span><strong>${esc(id)}</strong>${reference?`<small>${esc(reference)}</small>`:''}${recovery}${repeat}${t5}${context}${baseNote(sample)}</span><small>${esc(sample.source_label||`L.${sample.line}`)}</small>`;
    const occurrence=sample.navigation_id ? `<button type='button' class='robot-occurrence' data-source-navigate='${esc(sample.navigation_id)}' disabled>${content}</button>` :
      `<div class='robot-occurrence'>${content}</div>`;
    const sources=[...(sample.turntable_steps||[]),...(sample.proofs||[])];
    if(sample.t5_proof)sources.push(sample.t5_proof);
    const steps=sources.map(step=>
      `<button type='button' data-source-navigate='${esc(step.navigation_id)}' title='${esc(step.source_label||`L.${step.line}`)}' disabled>${esc(step.label)} · ${esc(step.time_str)}</button>`).join('');
    return occurrence+(steps?`<div class='robot-proof-steps' aria-label='Preuves complémentaires'>${steps}</div>`:'');
  }
  function robotOccurrences(examples, label, qualification) {
    const recent=label||(examples.length===1?'Dernière occurrence':`${integer(examples.length)} dernières occurrences`);
    return examples.length?`<ul class='robot-occurrences' aria-label='${esc(recent)}'>${examples.map(sample=>`<li>${robotOccurrence(sample,qualification?.(sample))}</li>`).join('')}</ul>`:
      '<p class="muted">Exemples indisponibles dans ce rapport.</p>';
  }
  function robotReasonHtml(group, reason, count, examples, open) {
    const [label,description]=robotReasons[reason]||alphaEstimateReasons[reason]||[reason,'Motif non documenté pour cette version du rapport.'];
    const id=`robot-${group}-${reason}`;
    const suffix=t5Suffixes[reason]?.[0];
    const recovery=reason==='unknown_t3_recovery'?'<p class="report-note">Contrôler la butée, la liberté de la balance T3 et son retour au zéro.</p>':'';
    return `<details name='robot-reasons-${esc(group)}' class='report-reason robot-reason' data-open='${esc(id)}' ${open.has(id)?'open':''}><summary class='report-disclosure'><strong>${suffix?`<code>[${esc(suffix)}]</code> `:''}${esc(label)}</strong><b>${integer(count)}</b></summary><div class='report-reason-content'><p>${esc(description)}</p>${robotOccurrences(examples)}${recovery}</div></details>`;
  }
  function robotFamiliesHtml(group, entries, examples, open) {
    const families=robotFamilies.map(([key,label])=>{
      const reasons=entries.filter(([reason])=>(robotFamilyByReason.get(reason)||'proof')===key);
      return {key,label,reasons,total:reasons.reduce((sum,[,count])=>sum+count,0)};
    }).filter(family=>family.total>0).sort((a,b)=>b.total-a.total);
    return families.map(({key,label,reasons,total})=>{
      const id=`robot-family-${group}-${key}`;
      const children=reasons.map(([reason,count])=>robotReasonHtml(group,reason,count,examples?.[reason]||[],open)).join('');
      return `<details name='robot-families-${esc(group)}' class='report-reason robot-family' data-open='${id}' ${open.has(id)?'open':''}><summary class='report-disclosure'><strong>${esc(label)}</strong><b>${integer(total)}</b></summary><div class='robot-family-reasons'>${children}</div></details>`;
    }).join('');
  }
  function countReasons(reasons) {
    return Object.values(reasons||{}).reduce((sum,count)=>sum+count,0);
  }
  function reasonEntries(reasons) {
    return Object.entries(reasons||{}).filter(([,count])=>Number.isSafeInteger(count)&&count>0)
      .sort(([,a],[,b])=>b-a);
  }
  function robotPanel(key,title,count,description,body) {
    return `<section class='robot-panel robot-panel-${key}'><header>
      <h3>${title}</h3><strong>${integer(count)}</strong></header><div class='robot-reasons'>
      ${description?`<p class='report-note'>${description}</p>`:''}${body}</div></section>`;
  }
  function robotDetailCounts(metric,breakdown) {
    const confirmed=countReasons(breakdown?.confirmed),unconfirmed=countReasons(breakdown?.unconfirmed);
    return breakdown?.version===1&&confirmed+unconfirmed===metric?.total-metric?.count?{confirmed,unconfirmed}:null;
  }
  function robotDetailPanels(metric,breakdown,examples,open) {
    const counts=robotDetailCounts(metric,breakdown);
    return counts?`<div class='robot-panels'>
      ${robotPanel('confirmed','Prises confirmées hors compteur',counts.confirmed,'Prises enregistrées dont la qualification Alpha est incomplète.',
        robotFamiliesHtml('confirmed',reasonEntries(breakdown.confirmed),examples?.confirmed,open))}
      ${robotPanel('unconfirmed','Passages sans prise confirmée',counts.unconfirmed,'Passages vus dans Alpha dont la prise reste à confirmer.',
        robotFamiliesHtml('unconfirmed',reasonEntries(breakdown.unconfirmed),examples?.unconfirmed,open))}
      </div>`:'<p class="report-note">Détail indisponible. Régénérer le rapport depuis la trace.</p>';
  }
  function robotPickHtml(metric, breakdown, examples, open) {
    if(!goodBoxValues(metric).ratio)return '';
    const rule=metric.version===3?'Identifiée, mesurée et validée sur T5, puis prise par le robot.':
      'Ancien calcul. Régénérer le rapport pour utiliser la validation T5.';
    return `<section class='section robot-picks' id='bilan-prises-robot' tabindex='-1' aria-labelledby='robot-picks-title'>
      <header class='robot-picks-heading'><h2 id='robot-picks-title'>Bilan des prises robot</h2></header>
      <p class='report-note'>${rule}</p>
      ${robotDetailPanels(metric,breakdown,examples,open)}</section>`;
  }
  const alphaEstimateReasons={
    unknown_cb1_cb2:['UNKNOWN final · CB1 + CB2','Ce groupe reprend les UNKNOWN finaux du compteur caméra rattachés à leur parcours T5. Les contrôles T5 figurent sur la ligne de la boîte.'],
    replayed:['Nouveau passage observé','Le même produit et le même numéro de série ont été relus après le retrait.'],
    withdrawal_unseen:['Retrait non retrouvé','La boîte apparaît sur T5. La ligne de retrait individuel manque.'],
    reference_unconfirmed:['Référence produit incertaine','Le code produit manque ou a été remplacé sur T5.'],
    validation_unseen:['Validation T5 non retrouvée','Le retrait est journalisé. La validation de cette boîte reste à établir.'],
    dimensions_outside:['Dimensions hors tolérance','Les mesures disponibles dépassent les seuils d’estimation.'],
    measurement_unavailable:['Mesures non comparables','La comparaison avec la fiche produit est incomplète.'],
    passage_unlinked:['Parcours T5 incomplet','Le passage est compté. Sa création sur T5 reste à retrouver.'],
    camera_unconfirmed:['Lecture produit à confirmer','Le code produit reste à rattacher à une lecture CB1 ou CB2.'],
    ready_without_pick:['Prêtes sur T5 sans prise individuelle','Le produit a été lu, les mesures sont conformes et Alpha a validé la boîte.'],
    turntable_unconfirmed:['Quart de tour à confirmer','La largeur et la longueur concordent après échange. La rotation de cette boîte reste à confirmer.'],
  };
  const alphaDetailLabels={
    unknown_withdrawn:['Retrait individuel enregistré','Alpha a journalisé le retrait de la boîte de T5.'],
    unknown_withdrawal_unseen:['Retrait individuel non retrouvé','Le parcours T5 figure dans la trace. Son retrait individuel reste à confirmer.'],
    on_edge:['Boîte probablement sur la tranche','Échanger la largeur et la hauteur explique mieux les mesures de cette boîte.'],
    flat_rotation:['Longueur et largeur probablement inversées','Les dimensions suggèrent une rotation à plat.'],
    upright_rotation:['Longueur et hauteur probablement inversées','Les dimensions suggèrent une boîte posée sur son extrémité.'],
    other:['Autre orientation probable','Une autre orientation explique mieux les mesures. Le sens exact reste à vérifier.'],
    orientation_uncertain:['Orientation indécidable','Plusieurs orientations expliquent aussi bien les mesures.'],
    product_code_changed:['Autre code produit attribué','La trace indique un changement de code produit sur T5.'],
    product_code_missing:['Code produit absent dès la création','Alpha a créé la boîte sur T5 sans code produit.'],
    technical_code_assigned:['Code Alpha attribué sur T5','La trace indique le remplacement de la référence. Le motif reste à établir.'],
    created_with_technical_code:['Boîte créée sous un code Alpha','Les traces de ce cycle ne précisent pas le motif du code.'],
    camera_unknown_cb1:['UNKNOWN signalé par CB1','Le dernier résultat rattaché est un code inconnu. La trace l’associe au premier lecteur.'],
    camera_multiple_cb1:['Plusieurs codes lus sur CB1','Cette tentative lit plusieurs codes et Alpha signale des références différentes avec un résultat UNKNOWN. Une combinaison acceptée n’est pas incluse.'],
    camera_c4_disappearance:['Disparition de C4','La présence sur C4 disparaît sans arrivée confirmée sur T3 pour cette tentative. La trace ne permet pas de conclure à un retrait manuel ni à un défaut de capteur.'],
    camera_unknown_cb2:['UNKNOWN signalé par CB2','Le dernier résultat rattaché est un code inconnu. La trace l’associe au deuxième lecteur.'],
    camera_unknown_cb1_cb2:['UNKNOWN signalé par CB1 et CB2','Les deux lecteurs ont signalé un code inconnu pendant ce passage.'],
    t5_removal_logged:['Suppression de la boîte sur T5','Alpha a journalisé la suppression de cette boîte de sa liste.'],
    t5_clear_logged:['Effacement de la liste T5','La boîte figurait encore dans la liste lors de l’effacement.'],
    valid_box_without_withdrawal:['Boîte validée sur T5','La ligne de validation est retrouvée pour cette boîte.'],
    ready_evacuated:['Prêtes sur T5, évacuées au vidage','Le bloc de vidage mentionne ces boîtes individuellement.'],
    ready_cleared:['Prêtes lors de l’effacement de la liste T5','Ces boîtes figuraient sur T5 au moment de l’effacement de la liste.'],
    ready_waiting:['Prêtes sans retrait retrouvé','Le retrait individuel reste à retrouver pour ces boîtes.'],
    ready_removed:['Prêtes puis supprimées du suivi T5','Alpha a journalisé la suppression individuelle de ces boîtes.'],
    turntable_unconfirmed:['Rotation à confirmer','Vérifier la suite du retrait individuel et les messages du moteur du plateau.'],
    t5_without_followup:['Suite du cycle T5 inconnue','Le dernier événement rattaché est la création ou la mesure sur T5.'],
    read_without_t5:['Code produit lu, création T5 non retrouvée','Le résultat caméra est journalisé. La création de cette boîte sur T5 reste à retrouver.'],
    id_b_without_t5:['Boîte suivie en amont','Un identifiant de boîte apparaît avant T5. La création reste à retrouver.'],
    trace_upstream_only:['Passage visible en amont','Les traces s’arrêtent aux événements précédant la création sur T5 pour ce passage.'],
    unlinked_unattributed:['Passages à rapprocher','Les traces permettent de chiffrer ces passages. Leur rattachement à des lignes individuelles reste à établir.'],
    replay_after_validation:['Boîte relue après validation T5','La boîte avait été validée puis retirée de T5 avant de réapparaître.'],
    replay_after_turn:['Boîte relue après un quart de tour','Le moteur avait accepté le quart de tour après son retrait.'],
    replay_after_measurements:['Boîte relue après des mesures conformes','Les dimensions concordaient avant le nouveau passage.'],
    measured_without_validation:['Dimensions relevées sans validation','La trace contient une mesure complète sous le code produit.'],
    measurements_invalid:['Dimensions incomplètes','Une dimension mesurée ou la dimension correspondante en base est nulle.'],
    measurements_unseen:['Mesures non retrouvées sous le code produit','Aucune mesure correspondante à cette référence n’a pu être reliée au cycle.'],
    outside_width:['Écart de largeur','L’écart dépasse 3 mm en largeur.'],
    outside_height:['Écart de hauteur','L’écart dépasse 3 mm en hauteur.'],
    outside_length:['Écart de longueur','L’écart dépasse 5 mm en longueur.'],
    outside_multiple:['Écarts sur plusieurs dimensions','Plusieurs dimensions dépassent les seuils d’estimation.'],
  };
  const beforePickTitle='Passages sans prise confirmée';
  const alphaBeforePickTitle='Sans prise confirmée';
  const beforePickRefusalTitle='Refus et suppressions';
  const alphaConfirmedTitle='Prises confirmées';
  const alphaWithdrawnTitle='Prises confirmées hors qualification';
  const alphaUncoveredTitle='Passages non couverts';
  const beforePickGroups={
    individual:['Refus ou suppressions individuelles','Une ligne Alpha identifie le refus ou la suppression du cycle.'],
    drain:['Boîtes évacuées lors d’un vidage collectif','Chaque boîte est identifiée dans un bloc de vidage complet.'],
    uncertain:['Suite à vérifier','Les preuves disponibles laissent la fin du passage ouverte.'],
  };
  const beforePickDetails={
    ready_at_drain:['Prêtes sur T5 lors du vidage','Alpha avait validé ces boîtes après une lecture produit et des mesures conformes.'],
    other_at_drain:['Autres boîtes du vidage','Le bloc de vidage liste ces boîtes avec leur identifiant.'],
    width_under_2_removal:['Largeur inférieure à 2 mm et C9 inactif','Alpha enregistre ce motif et confirme la suppression du même IdA.'],
    removal_reason_unknown:['Motif à préciser','La suppression de la boîte est journalisée. Son motif reste à établir.'],
    removed_too_close:['Trop proche d’une autre boîte','Alpha a marqué la boîte à détruire car l’écart avec sa voisine sur T5 était insuffisant.'],
    withdrawal_conflict:['Retrait à vérifier','La ligne de retrait et la création sur T5 portent des références différentes.'],
    cycle_end_unseen:['Fin du cycle non retrouvée','Le rapport retrouve la boîte sur T5 et sa dernière preuve disponible.'],
    passage_unlinked:['Création T5 non retrouvée','Le passage est visible en amont de T5.'],
    unlinked_unattributed:['Passages sans rattachement individuel','Le compteur global et le rapprochement des lignes ne concordent pas. Le rapport affiche l’écart sans attribuer ces passages à des lignes incertaines.'],
  };
  const alphaEstimatedKeys=new Set(['t5_validated','quarter_turn','fallback_dimensions']);
  const alphaEstimateMethod='La trace Alpha indique les validations et les retraits. Oméga peut confirmer la destination finale.';
  const alphaQualificationMethod='Une prise qualifiée réunit une lecture produit, des mesures conformes, une validation T5 et un retrait individuel. Seuils de ±3 mm en largeur et en hauteur, ±5 mm en longueur.';
  function alphaEstimateCoverage(metric) {
    const notes=[];
    if(Number.isInteger(metric.camera_unknown_total))notes.push(`UNKNOWN finaux CB1 + CB2 · ${integer(metric.camera_unknown_total)} au compteur caméra, ${integer(metric.reasons?.unknown_cb1_cb2)} rattachés au détail T5.`);
    if(metric.fallback_passages)notes.push(`Comparaison dimensionnelle pour ${integer(metric.fallback_passages)} passages · ±3 mm en largeur et en hauteur, ±5 mm en longueur.`);
    if(metric.unvalidated_segments)notes.push(`Validation T5 absente du journal sur des segments couvrant ${integer(metric.unvalidated_segments)} passages.`);
    if(metric.unavailable_sources?.length)notes.push(`Sources Alpha indisponibles · ${metric.unavailable_sources.join(', ')}.`);
    return notes.join(' ');
  }
  const alphaPageSize=20;
  function alphaQualificationContext(sample,primaryDetail) {
    const reason=sample.qualification_reason, detail=sample.qualification_detail;
    if(!reason || primaryDetail===detail)return '';
    if(reason==='unknown_cb1_cb2')return alphaEstimateReasons[reason][0];
    if(reason==='ready_without_pick')return primaryDetail==='ready_at_drain'?'':'Prête sur T5';
    const description=(alphaDetailLabels[detail]||robotReasons[detail])?.[0];
    if(reason==='withdrawal_unseen'&&!description)return '';
    return description||alphaEstimateReasons[reason]?.[0]||'';
  }
  function occurrencePage(rows,page,renderRows) {
    const start=page*alphaPageSize;
    const end=Math.min(start+alphaPageSize,rows.length);
    const pagination=rows.length>alphaPageSize?
      `<nav class='alpha-pagination' aria-label='Pages des occurrences'><span class='alpha-page-range' aria-live='polite'>${integer(start+1)} à ${integer(end)} sur ${integer(rows.length)}</span><div><button type='button' class='small' data-alpha-page='${page-1}' data-alpha-direction='previous' ${page===0?'disabled':''}>Précédentes</button><button type='button' class='small' data-alpha-page='${page+1}' data-alpha-direction='next' ${end===rows.length?'disabled':''}>Suivantes</button></div></nav>`:'';
    return pagination+renderRows(rows.slice(start,end));
  }
  function alphaOccurrencePage(group,page,detail) {
    return occurrencePage(group.occurrences||[],page,rows=>
      robotOccurrences(rows,'Passages du sous-motif',sample=>alphaQualificationContext(sample,detail)));
  }
  function alphaSubgroupsHtml(groups,reason,key,open,beforePick,scenarios='') {
    const subgroups=Object.entries(groups||{}).sort(([,a],[,b])=>b.count-a.count);
    return subgroups.map(([detail,group])=>{
      const [title,explanation]=(beforePick?beforePickDetails[detail]:null)||alphaDetailLabels[detail]||robotReasons[detail]||[detail,''];
      const id=`${key}-${detail}`, suffix=t5Suffixes[detail]?.[0];
      const entries=group.occurrences?.length?"<div data-alpha-list></div>":'';
      return `<details class='alpha-subgroup' name='${esc(key)}' data-open='${esc(id)}' data-alpha-parent='${esc(reason)}' data-alpha-detail='${esc(detail)}' ${open.has(id)?'open':''}>
        <summary class='report-disclosure'><strong>${esc(title)}${suffix?` <code>[${esc(suffix)}]</code>`:''}</strong><b>${integer(group.count)}</b></summary>
        <div class='alpha-subgroup-content'><p>${esc(explanation)}</p>${detail==='camera_unknown_cb1'?scenarios:''}${entries}</div></details>`;
    }).join('')+(scenarios&&!groups?.camera_unknown_cb1?`<details class='alpha-subgroup' data-open='cb1-scenarios' ${open.has('cb1-scenarios')?'open':''}>
      <summary class='report-disclosure'><strong>${alphaDetailLabels.camera_unknown_cb1[0]}</strong></summary>
      <div class='alpha-subgroup-content'>${scenarios}</div></details>`:'');
  }
  function alphaStorageReasonHtml(metric,reason,count,open,beforePick=false,scenarios='') {
    const groups=metric.details?.[reason];
    if(!groups&&!scenarios)return robotReasonHtml('estimate-other',reason,count,metric.examples?.[reason]||[],open);
    const [label,description]=(beforePick?beforePickGroups:alphaEstimateReasons)[reason]||[reason,''];
    const panel=beforePick?'before-pick':'robot-estimate-other';
    const groupName=beforePick?'':" name='alpha-estimate-reasons'";
    const key=`${panel}-${reason}`;
    const children=alphaSubgroupsHtml(groups,reason,key,open,beforePick,scenarios);
    return `<details class='alpha-reason'${groupName} data-open='${esc(key)}' ${open.has(key)?'open':''}>
      <summary class='report-disclosure'><strong>${esc(label)}</strong><b>${integer(count)}</b></summary>
      <div class='alpha-reason-content'><p class='report-note'>${esc(description)}</p>${children}</div></details>`;
  }
  function beforePickBreakdown(metric) {
    const groups=['individual','drain'].map(reason=>[reason,metric.reasons[reason]||0]).filter(([,count])=>count>0);
    return {groups,subtotal:groups.reduce((sum,[,count])=>sum+count,0),uncertain:metric.reasons.uncertain||0};
  }
  function beforePickHtml(metric,open,embedded=false,scenarios='') {
    if(!metric)return '';
    const key='before-robot-pick';
    const refusalKey='before-pick-refusals', breakdown=beforePickBreakdown(metric);
    const groups=breakdown.groups.map(([reason,count])=>alphaStorageReasonHtml(metric,reason,count,open,true)).join('');
    const refusals=breakdown.subtotal?`<details class='alpha-reason' data-open='${refusalKey}' ${open.has(refusalKey)?'open':''}>
      <summary class='report-disclosure'><strong>${beforePickRefusalTitle}</strong><b>${integer(breakdown.subtotal)}</b></summary>
      <div class='before-pick-refusals'>${groups}</div></details>`:'';
    const uncertain=breakdown.uncertain?alphaStorageReasonHtml(metric,'uncertain',breakdown.uncertain,open,true,scenarios):
      alphaSubgroupsHtml(null,'uncertain','before-pick-uncertain',open,true,scenarios);
    return `<details class='${embedded?'alpha-reason':'section'} before-pick' id='bilan-sans-prise' data-open='${key}' ${open.has(key)?'open':''}>
      <summary class='report-disclosure'><strong>${embedded?alphaBeforePickTitle:beforePickTitle}</strong><b>${metric.available?integer(metric.count):'—'}</b></summary>
      ${metric.available?'':"<p class='report-note'>Détail indisponible dans les sources analysées.</p>"}
      ${!embedded&&metric.unavailable_sources?.length?`<p class='report-note'>Sources Alpha indisponibles · ${esc(metric.unavailable_sources.join(', '))}.</p>`:''}
      ${metric.available||scenarios?`<div class='alpha-reasons'>${(refusals+uncertain)||'<p class="report-note">Aucun passage relevé dans ce volet.</p>'}</div>`:''}</details>`;
  }
  function alphaPassageBreakdown(metric,before) {
    if(!before||!Number.isInteger(metric?.withdrawn_outside)||metric.total<=0||metric.observed>metric.total)return null;
    const summary=metric.pick_summary;
    const without=summary?summary.without:(before.available?before.count:null);
    const confirmed=summary?summary.confirmed:metric.count+metric.withdrawn_outside;
    const uncovered=summary?summary.uncovered:metric.total-confirmed-(without||0);
    if(!Number.isInteger(uncovered)||uncovered<0)return null;
    const reasons={},details={};
    for(const [reason,groups] of Object.entries(metric.details||{})){
      for(const [detail,group] of Object.entries(groups)){
        const occurrences=(group.occurrences||[]).filter(sample=>sample.withdrawal_confirmed);
        if(!occurrences.length)continue;
        (details[reason]??={})[detail]={count:occurrences.length,occurrences};
        reasons[reason]=(reasons[reason]||0)+occurrences.length;
      }
    }
    const unknownWith=reasons.unknown_cb1_cb2||0;
    const unknownTotal=metric.reasons.unknown_cb1_cb2||0;
    const unknown=unknownTotal?`UNKNOWN finaux CB1 + CB2 · ${integer(unknownWith)} avec retrait confirmé, ${integer(unknownTotal-unknownWith)} sans prise confirmée.`:'';
    return {confirmed,withdrawn:{count:metric.withdrawn_outside,reasons,details},before,without,uncovered,unknown};
  }
  function alphaConfirmedTypes(metric) {
    return [['Prises directes',metric.reasons.t5_validated||0],['Après quart de tour',metric.quarter_turn_count||0]].filter(([,count])=>count);
  }
  function alphaPickSections(metric,breakdown) {
    function reasons(entries,source,labels) {
      return entries.map(([key,count])=>{
        const [label,description]=labels[key]||robotReasons[key]||[key,''];
        return {key,label,count,description,groups:source.details?.[key],examples:source.examples?.[key]};
      });
    }
    const qualified=alphaConfirmedTypes(metric).map(([label,count],key)=>({
      key:String(key),label,count,description:label==='Prises directes'?
        'Lecture produit, mesures conformes, validation sur T5 et retrait individuel.':
        'Inversion longueur–largeur et quart de tour observé après le retrait.',
    }));
    const before=breakdown.before;
    const without=beforePickBreakdown(before);
    return [
      {key:'qualified',label:'Prises qualifiées',count:metric.count,rows:qualified},
      {key:'withdrawn',label:alphaWithdrawnTitle,count:breakdown.withdrawn.count,
       rows:reasons(reasonEntries(breakdown.withdrawn.reasons),breakdown.withdrawn,alphaEstimateReasons)},
      {key:'without',label:alphaBeforePickTitle,count:breakdown.without,
       rows:reasons([...without.groups,...(without.uncertain?[['uncertain',without.uncertain]]:[])],before,beforePickGroups)},
    ].filter(section=>section.count!==null);
  }
  function alphaPickDistributionHtml(section,selected,open,scenarios) {
    const {rows}=section;
    const before=section.key==='without';
    const row=rows.find(item=>item.key===selected)||rows[0];
    if(!row)return alphaSubgroupsHtml(null,'uncertain','alpha-pick-without',open,before,before?scenarios:'')||
      '<p class="report-note">Aucun motif détaillé dans ce volet.</p>';
    const detailKey=`alpha-pick-${section.key}-${row.key}`;
    const showScenarios=before&&(row.key==='uncertain'||!rows.some(item=>item.key==='uncertain'));
    const children=alphaSubgroupsHtml(row.groups,row.key,detailKey,open,before,showScenarios?scenarios:'');
    const part=item=>section.count>0?100*item.count/section.count:0;
    const segments=rows.map(item=>`<span style='--part:${part(item)}%' class='${item===row?'is-selected':''}'></span>`).join('');
    const choices=rows.map(item=>`<button type='button' class='alpha-pick-choice' data-pick-reason='${esc(item.key)}' aria-pressed='${item===row}'>
      <span>${esc(item.label)}</span><b>${integer(item.count)}</b><small>${number(part(item))} %</small></button>`).join('');
    return `<div class='pick-distribution-strip' aria-hidden='true'>${segments}</div>
      <div class='alpha-pick-reasons' role='group' aria-label='Motifs'>${choices}</div>
      <section class='pick-distribution-detail ${before?'before-pick':''}' aria-label='${esc(row.label)}'>
        <header><h3>${esc(row.label)}</h3><b>${integer(row.count)}</b></header>
        ${row.description?`<p>${esc(row.description)}</p>`:''}
        ${children||(row.examples?.length?robotOccurrences(row.examples):'')}</section>`;
  }
  function alphaPickChartHtml(metric,breakdown) {
    if(!breakdown||(breakdown.confirmed===null&&breakdown.without===null))return '';
    const rejected=new Map();
    for(const groups of Object.values(breakdown.before.details||{})){
      for(const [reason,group] of Object.entries(groups)){
        const label=(beforePickDetails[reason]||alphaDetailLabels[reason]||robotReasons[reason])?.[0]||'Motif à préciser';
        rejected.set(label,(rejected.get(label)||0)+group.count);
      }
    }
    const segments=[
      {key:'qualified',label:'Qualifiées',title:'Prises qualifiées',count:metric.count,color:'#2e8062',rows:alphaConfirmedTypes(metric)},
      {key:'withdrawn',label:'Hors qualification',title:alphaWithdrawnTitle,count:breakdown.withdrawn.count,color:'#dfa92f',
       rows:reasonEntries(breakdown.withdrawn.reasons).map(([reason,count])=>[(alphaEstimateReasons[reason]||robotReasons[reason])?.[0]||'Motif à préciser',count])},
      {key:'without',label:alphaBeforePickTitle,title:alphaBeforePickTitle,count:breakdown.without,color:'#c74c5b',
       rows:[...rejected].sort(([,a],[,b])=>b-a)},
      {key:'uncovered',label:'Non couverts',title:alphaUncoveredTitle,count:breakdown.uncovered,color:'#8c9aa7',rows:[]},
    ];
    return pickChartHtml(segments,metric.total,'Prises par passage','passages');
  }
  function pickChartHtml(categories,total,caption,unit) {
    const segments=categories.filter(segment=>segment.count>0);
    if(!segments.length||!(total>0))return '';
    let start=0;
    const arcs=segments.map(({key,count,color})=>{
      const percent=100*count/total;
      const arc=`<circle data-pick-slice='${key}' cx='56' cy='56' r='43' stroke='${color}' pathLength='100' stroke-dasharray='${percent} ${100-percent}' stroke-dashoffset='${-start}'/>`;
      start+=percent;
      return arc;
    }).join('');
    const legend=segments.map(({key,label,count,color})=>`<button type='button' class='pick-chart-key' data-pick-slice='${key}' aria-controls='pick-detail-${key}' aria-expanded='false'>
      <i style='background:${color}' aria-hidden='true'></i><span>${esc(label)}</span><b>${integer(count)}</b></button>`).join('');
    const panels=segments.map(({key,label,title,count,rows,description})=>`<div class='pick-chart-detail' id='pick-detail-${key}' data-pick-detail='${key}' hidden>
      <div class='pick-chart-detail-heading'><strong>${esc(title||label)}</strong><b>${integer(count)}</b><button type='button' data-pick-close aria-label='Fermer le détail'>×</button></div>
      ${rows?.length?`<dl>${rows.map(([label,value])=>`<div><dt>${esc(label)}</dt><dd>${integer(value)}</dd></div>`).join('')}</dl>`:
        `<p>${esc(description||'Passages dont la source reste à vérifier.')}</p>`}</div>`).join('');
    return `<section class='pick-chart' aria-label='${caption}'><button type='button' class='health-caption pick-chart-open' data-pick-open aria-controls='bilan-prises-robot'>${caption}</button>
      <svg viewBox='0 0 112 112' class='pick-chart-ring' aria-hidden='true'><circle cx='56' cy='56' r='43' stroke='#e1e8ed'/><g transform='rotate(-90 56 56)'>${arcs}</g>
      <text x='56' y='55' class='pick-chart-total'>${integer(total)}</text><text x='56' y='69'>${unit}</text></svg>
      <div class='pick-chart-legend'>${legend}</div>${panels}</section>`;
  }
  function connectPickChart(chart,openBilan) {
    const panels=chart.querySelectorAll('[data-pick-detail]'), keys=chart.querySelectorAll('button[data-pick-slice]');
    let active=null;
    function show(key) {
      active=key;
      panels.forEach(panel=>panel.hidden=panel.dataset.pickDetail!==key);
      keys.forEach(button=>button.setAttribute('aria-expanded',String(button.dataset.pickSlice===key)));
    }
    function preview(event) {
      if(event.pointerType==='touch')return;
      const slice=event.target.closest('[data-pick-slice]');
      if(slice)show(slice.dataset.pickSlice);
    }
    chart.addEventListener('pointerover',preview);
    chart.addEventListener('focusin',preview);
    chart.addEventListener('pointerleave',()=>{if(!chart.contains(document.activeElement))show(null);});
    chart.addEventListener('focusout',event=>{if(!chart.contains(event.relatedTarget))show(null);});
    chart.addEventListener('click',event=>{
      const slice=event.target.closest('[data-pick-slice]');
      if(event.target.closest('[data-pick-close]'))close();
      else if(!event.target.closest('[data-pick-detail]')){
        show(null);
        openBilan(slice?.dataset.pickSlice||'full');
      }
    });
    function close() {
      const button=[...keys].find(key=>key.dataset.pickSlice===active);
      if(chart.contains(document.activeElement))button?.focus();
      show(null);
    }
    chart.addEventListener('keydown',event=>{if(event.key==='Escape'&&active){event.preventDefault();close();}});
  }
  function alphaWithdrawnHtml(withdrawn,open) {
    if(!withdrawn.count)return '';
    const key='alpha-withdrawn-outside';
    const groups=reasonEntries(withdrawn.reasons).map(([reason,count])=>alphaStorageReasonHtml(withdrawn,reason,count,open)).join('');
    return `<details class='alpha-reason' data-open='${key}' ${open.has(key)?'open':''}>
      <summary class='report-disclosure'><strong>${alphaWithdrawnTitle}</strong><b>${integer(withdrawn.count)}</b></summary>
      <div class='alpha-reasons alpha-status-groups'>${groups}</div></details>`;
  }
  function alphaQualifiedHtml(metric,open,embedded=false) {
    if(!metric.available)return '';
    const key='alpha-confirmed-types', types=alphaConfirmedTypes(metric);
    const total=`<strong>Prises qualifiées</strong><b>${integer(metric.count)}</b>`;
    const rows=types.length?`<dl>${types.map(([label,count])=>`<div><dt>${label}</dt><dd>${integer(count)}</dd></div>`).join('')}</dl>`:'';
    if(embedded)return `<div class='alpha-qualified'>
      <p class='alpha-qualified-total'>${total}</p>${rows}</div>`;
    if(!types.length)return `<div class='alpha-readiness alpha-qualified-empty'>${total}</div>`;
    return `<details class='alpha-readiness' data-open='${key}' ${open.has(key)?'open':''}>
      <summary class='report-disclosure'>${total}</summary>${rows}</details>`;
  }
  function alphaConfirmedHtml(metric,breakdown,open) {
    if(breakdown.confirmed===null||(!metric.pick_summary&&!metric.available&&!breakdown.confirmed))return '';
    const key='alpha-confirmed';
    const groups=alphaQualifiedHtml(metric,open,true)+alphaWithdrawnHtml(breakdown.withdrawn,open);
    return `<details class='alpha-readiness' data-open='${key}' ${open.has(key)?'open':''}>
      <summary class='report-disclosure'><strong>${alphaConfirmedTitle}</strong><b>${integer(breakdown.confirmed)} / ${integer(metric.total)}</b></summary>
      <div class='alpha-reasons alpha-status-groups'>${groups||'<p class="report-note">Aucun retrait individuel attesté pour ces passages.</p>'}</div>
    </details>`;
  }
  function alphaStorageHtml(metric,open,qualified=false,breakdown=null,hasDistribution=false,scenarios='') {
    const coverage=alphaEstimateCoverage(metric);
    const groups=breakdown?'':reasonEntries(metric.reasons)
      .filter(([key])=>!alphaEstimatedKeys.has(key)).map(([key,count])=>alphaStorageReasonHtml(metric,key,count,open)).join('');
    const counts=hasDistribution?"<div class='pick-distribution'></div>":
      breakdown?`<div class='alpha-passage-band'>${alphaConfirmedHtml(metric,breakdown,open)}
        ${breakdown.without!==null?beforePickHtml(breakdown.before,open,true,scenarios):''}</div>`:qualified?alphaQualifiedHtml(metric,open):'';
    const otherPassages=breakdown?(breakdown.uncovered?`<p class='report-note'>${alphaUncoveredTitle} · <strong>${integer(breakdown.uncovered)}</strong></p>`:''):metric.available?
      `<section class='alpha-exceptions'><header><h3>${qualified?'Passages hors compteur':'Passages hors estimation'}</h3><strong>${integer(metric.total-metric.count)}</strong></header>
        <div class='alpha-reasons'>${groups||'<p class="report-note">Tous les passages sont inclus dans le compteur.</p>'}</div></section>`:'';
    return `<section class='section robot-picks alpha-storage' id='bilan-prises-robot' tabindex='-1' aria-labelledby='robot-picks-title'>
      <header class='robot-picks-heading'><h2 id='robot-picks-title'>${qualified?'Fiabilité par passage':'Rangement estimé côté Alpha'}</h2></header>
      <p class='report-note'>${metric.available?(qualified?alphaQualificationMethod:alphaEstimateMethod):'Détail indisponible. Recharger la trace pour vérifier les preuves T5.'}</p>
      ${coverage?`<p class='report-note estimate-coverage'>${esc(coverage)}</p>`:''}
      ${counts}
      ${breakdown?.unknown?`<p class='report-note'>${esc(breakdown.unknown)}</p>`:''}
      ${otherPassages}</section>`;
  }
  const cameraScenariosNote='Ces observations comptent des tentatives. Une même boîte peut être relue. Les effectifs restent distincts du nombre de passages sans prise confirmée.';
  function cameraScenariosHtml(groups,open) {
    if(!groups||!Object.keys(groups).length)return '';
    return `<div class='cb1-attempts'><p class='report-note'>${cameraScenariosNote}</p>
      ${alphaSubgroupsHtml(groups,'camera_scenarios','camera-scenarios',open,false)}</div>`;
  }
  const omegaLabels={
    stored:'Rangements confirmés', returned:'Zone de retour Alpha', omega_return:'Zone de retour Oméga',
    ejected:'Sorties', legacy_deposits:'Dépôts à reclasser', unknown:'Destination à vérifier',
    unmatched:'Suivi Oméga indisponible',
  };
  const omegaDestinationDetails={
    stored:['#2d806c','Rangement confirmé par Oméga sur une étagère ou dans une goulotte.'],
    returned:['#a8682e','Dépôt en zone de retour Alpha, à la sortie 99. Une nouvelle tentative peut suivre.'],
    omega_return:['#815d96','Dépôt confirmé en zone de retour du robot Oméga.'],
    ejected:['#38739e','Délivrance confirmée vers une sortie client.'],
    legacy_deposits:['#815d96','Dépôts enregistrés dans une ancienne version du rapport.'],
    unknown:['#697d91','La prise est établie. La destination reste à confirmer.'],
    unmatched:['#a6b6c5','La prise est enregistrée côté Alpha. Sa suite dans Oméga reste à retrouver.'],
  };
  function omegaDestinations(outcomes) {
    const {counts}=outcomes;
    const rows=[['stored',counts.stored],['returned',counts.returned]];
    if('omega_return' in counts) {
      rows.push(['omega_return',counts.omega_return]);
      if(counts.ejected)rows.push(['ejected',counts.ejected]);
    }else if(counts.ejected)rows.push(['legacy_deposits',counts.ejected]);
    return rows;
  }
  function omegaPickSections(outcomes) {
    const destinations=[...omegaDestinations(outcomes),
      ...['unknown','unmatched'].filter(key=>outcomes.counts[key]>0).map(key=>[key,outcomes.counts[key]])];
    return destinations.map(([key,count])=>{
      const [color,description]=omegaDestinationDetails[key];
      return {key,count,color,description,label:omegaLabels[key]};
    });
  }
  const omegaCoverage=outcomes=>outcomes.covered<outcomes.picks
    ? `Oméga couvre ${integer(outcomes.covered)} des ${integer(outcomes.picks)} prises enregistrées.`
    : `${integer(outcomes.picks)} prises suivies dans Oméga.`;
  const omegaNoMatches='Aucune prise rapprochée dans les traces Oméga.';
  function omegaSourcesHtml(outcomes,open) {
    if(!outcomes.files.length&&!outcomes.issues.length)return '';
    const sources=[...outcomes.files,...outcomes.issues];
    return `<details class='omega-sources' data-open='omega-sources' ${open.has('omega-sources')?'open':''}><summary>Fichiers utilisés</summary>${list(sources)}</details>`;
  }
  // Lecture en clair des lignes connues du journal ; la ligne brute reste affichée dessous.
  const omegaActions=[
    [/T5-DEL-PACK@Ok/,'Prise confirmée à l’Alpha'],
    [/GRIPPER GET\b/,'Prise de la boîte par le gripper'],
    [/GRIPPER PUTE\b.*\s([A-Z]\d+)\s*$/,found=>`Rangement demandé sur l’étagère ${found[1]}`],
    [/GRIPPER PUTA\b.*\s([A-Z]\d+)\s*$/,found=>`Rangement demandé en goulotte ${found[1]}`],
    [/GRIPPER PUTE\b/,'Rangement demandé sur une étagère'],
    [/GRIPPER PUTA\b/,'Rangement demandé en goulotte'],
    [/GRIPPER EMPTY/,'Dépôt demandé au gripper'],
    [/GRIPPER IDENTIFYPACK/,'Identification de la boîte demandée'],
    [/ajout d.tail boite dans goul\.:\s+([A-Z]\d+)/i,found=>`Ajout au stock de la goulotte ${found[1]}`],
    [/PacksOnGripper/,'Contenu du gripper avant l’opération'],
    [/Dim\. lues/,'Dimensions relues au dépôt'],
    [/(\d+) mm de boite\(s\) vu/,found=>`${found[1]} mm de boîte vus au dépôt`],
    [/Aucune boite vue/,'Aucune boîte vue au dépôt'],
    [/zone d.[ée]jection (\d+)/,found=>`Déplacement vers la sortie ${found[1]}`],
    [/vider tous ces produits.*sortie (\d+)/,found=>`Vidage demandé en sortie ${found[1]}`],
    [/vide toutes ces boites.*zone de retour/,'Vidage demandé en zone de retour Oméga'],
    [/demande mesure/,'Remesure de la boîte demandée'],
    [/dimensions \(lxHxL\) correctes/,'Dimensions conformes à la base'],
    [/dimensions \(lxHxL\) non conformes/,'Dimensions non conformes'],
    [/MAJ des dimensions/,'Dimensions de la boîte mises à jour'],
    [/compteur d.erreur de d[ée]placement/i,'Erreur de déplacement'],
    [/Tgripper = ([\d,.]+)s\s+rep ?= ?'OK'/,found=>`Commande réussie en ${found[1]} s`],
    [/rep ?= ?'OK'/,'Commande réussie'],
    [/rep ?= ?'Err/,'Commande en échec'],
    [/idCB([12]):/,found=>`Lecture par la caméra CB${found[1]}`],
  ];
  function omegaActionText(text) {
    for(const [pattern,label] of omegaActions){
      const found=pattern.exec(text||'');
      if(found)return typeof label==='string'?label:label(found);
    }
    return '';
  }
  const omegaMoment=(time='')=>{
    const [day,clock]=time.includes(' ')?time.split(' '):['',time];
    return {day,clock:clock.split('.')[0]};
  };
  function omegaProofList(rows,caseTime='') {
    if(!rows?.length)return '<p class="report-note">Extrait indisponible dans ce rapport.</p>';
    const file=rows.every(row=>row.file===rows[0].file)?rows[0].file:'';
    return `${file?`<p class='omega-proof-file'>${esc(file)}</p>`:''}<ol class='omega-proof-list'>${rows.map(row=>{
      const time=caseTime&&row.time?.slice(0,10)===caseTime.slice(0,10)?row.time.slice(11):row.time;
      const line=[file?'':row.file,`L.${row.line}`].filter(Boolean).join(' · ');
      const label=row.label||omegaActionText(row.text);
      return `<li><time>${esc(time)}</time><div>${label?`<strong>${esc(label)}</strong>`:''}${row.text?`<code>${esc(row.text)}</code>`:''}</div>
        ${row.navigation_id?`<button type='button' class='trace-line' data-source-navigate='${esc(row.navigation_id)}' aria-label='${esc(`Ouvrir ${row.file}, ligne ${row.line}`)}' disabled>${esc(line)}</button>`:`<span>${esc(line)}</span>`}</li>`;
    }).join('')}</ol>`;
  }
  const omegaFollowupLabels={PUTE:'Rangement sur étagère demandé (PUTE)',PUTA:'Rangement en goulotte demandé (PUTA)',
    EMPTY:'Vidage demandé (EMPTY)',movement_error:'Erreur de déplacement',
    other:'Autre action',unattributed:'Suite non attribuable à cette boîte',end_of_trace:'Fin de la trace Oméga',
    PUTE_failed:'Échec PUTE sur étagère',PUTA_failed:'Échec PUTA en goulotte'};
  const omegaBreakdownLabels={...omegaFollowupLabels,PUTE:'Étagères du robot',PUTA:'Goulottes de l’automate',
    stock:'Goulottes, ajout au stock',EMPTY:'Vidage en zone de retour'};
  const omegaReturnLabels={
    dimensions:'Dimensions non conformes signalées',measure_failed:'Échec de remesure signalé',
    unreadable:'Code-barres non lu',oversize:'Hors gabarit signalé',turn_error:'Défaut du plateau tournant',
    measured_turn:'Remesure validée et quart de tour',measured:'Remesure validée seule',
    measure_unconfirmed:'Remesure sans validation retrouvée',turned:'Quart de tour seul',
    no_operation:'Sans remesure ni retournement observé',undetermined:'Motif non déterminé',
    atypical:'Séquence atypique après échec de rangement',
  };
  const omegaAfterLabels={stored:'Rangée ensuite',returned:'Revenue une nouvelle fois',omega_return:'Déposée en retour Oméga',
    ejected:'Sortie client',read:'Revue, sans nouvelle prise',unknown:'Reprise, destination à vérifier',
    unmatched:'Reprise, sans suivi Oméga',unlinked:'Pas de suite retrouvée'};
  const omegaLostLabels={similar:'Plusieurs boîtes semblables, impossible de trancher',not_seen:'Aucune boîte semblable en 30 minutes',
    serial_unseen:'Numéro de série jamais relu',ended:'Fin de la trace ou de l’activité peu après',unlinked:omegaAfterLabels.unlinked};
  /* Une suite probable garde sa propre valeur : elle ne se mélange jamais aux suites certaines. */
  const omegaAfterCode=sample=>sample.after_probable?`probable:${sample.after_return}`:sample.after_return;
  const omegaAfterColor=code=>omegaDestinationDetails[code]?.[0]||(code==='read'?'#38739e':'#a6b6c5');
  const omegaStepLabels={...omegaLabels,stored:'Rangement confirmé',returned:'Dépôt en zone de retour Alpha',
    omega_return:'Dépôt en zone de retour Oméga',ejected:'Sortie client',read:'Revue par l’Alpha'};
  const omegaHeadlines={
    stored:['rangement confirmé','rangements confirmés'],returned:['dépôt en zone de retour Alpha','dépôts en zone de retour Alpha'],
    omega_return:['dépôt en zone de retour Oméga','dépôts en zone de retour Oméga'],ejected:['sortie client','sorties client'],
    legacy_deposits:['dépôt à reclasser','dépôts à reclasser'],unknown:['prise à vérifier','prises à vérifier'],
    unmatched:['prise sans suivi Oméga','prises sans suivi Oméga'],
  };
  const omegaPanelTexts={returned:'Le robot a pris la boîte puis l’a déposée à la sortie 99. Une même boîte peut revenir plusieurs fois.',
    unknown:'Le robot a bien pris la boîte. La trace Oméga ne confirme ensuite ni rangement ni retour.'};
  const omegaGroupTitles={stored:'Lieu de rangement',returned:'Avant le dépôt',unknown:'Dernière action connue',omega_return:'Avant le dépôt'};
  const omegaSuffixes=new Map(Object.values(t5Suffixes).map(([suffix,label])=>[suffix,label]));
  /* Produit, motif et dimensions relevés à la prise. Une prise groupée ne désigne pas la boîte. */
  function omegaBox(sample) {
    const load=(sample.proof||[]).find(row=>/GRIPPER GET\b/.test(row.text||''))?.text||'';
    const [,code='',width,height,length,weight]=/GET 1x .*?Code:(\S*)(?: l:(\d+) h:(\d+) L:(\d+)mm(?: (-?[\d,.]+)g)?)?/.exec(load)||[];
    const notes=(sample.note||'').split(' · ').filter(Boolean);
    const base=notes.findIndex(part=>part.startsWith('Base : '));
    const reason=base<0?'':notes[base].slice(7);
    const motive=omegaSuffixes.get(/\[(\w+)\]$/.exec(code)?.[1])||(reason?reason[0].toUpperCase()+reason.slice(1):
      /^ALPHA-/.test(code)?'Produit non identifié':code?'Produit identifié, motif non précisé':'Motif non retrouvé');
    const lost=/^(Perdue sur T3), origine probable : (.+)$/;
    const remarks=base<0?notes:notes.slice(0,base), origin=remarks.map(part=>lost.exec(part)).find(Boolean);
    const [,product,reference='']=/^(.*?)(?:\s+(\d{13}))?$/.exec((base<0?'':notes.slice(base+1).join(' · '))||origin?.[2]||'');
    return {motive,product,reference:[reference,origin?'origine probable, perdue sur T3':''].filter(Boolean).join(' · '),
      remarks:remarks.filter(part=>!lost.test(part)),size:length?`${length} × ${width} × ${height} mm`:'',weight:weight?`${weight} g`:''};
  }
  function omegaGroups(outcomes,key) {
    const groups=key==='unknown'?outcomes.unknown_followups:outcomes.destination_breakdowns?.[key];
    return Object.entries(groups||{}).sort((a,b)=>b[1].count-a[1].count);
  }
  /* « Autre action » nomme l’action si tous les extraits montrent la même. */
  function omegaOtherLabel(family) {
    const seen=new Set(family.examples.map(sample=>omegaActionText(sample.next_action?.evidence?.[0]?.text)));
    const [text]=seen;
    return seen.size!==1||!text?omegaFollowupLabels.other:family.examples.length===family.count?text:
      `${omegaFollowupLabels.other}, par exemple : ${text[0].toLowerCase()+text.slice(1)}`;
  }
  const omegaGroupLabel=(key,kind,family)=>key==='unknown'&&kind==='other'&&family?omegaOtherLabel(family):(key==='unknown'?omegaFollowupLabels:key==='returned'?omegaReturnLabels:omegaBreakdownLabels)[kind]||kind;
  function omegaLastAction(sample,kind) {
    const action=sample.next_action, seen=omegaActionText(action?.evidence?.[0]?.text);
    if(action?.kind==='other'&&seen)return [seen,'Aucun dépôt confirmé ensuite'];
    const step=sample.last_step==='Prise acquittée par le gripper.'?'':sample.last_step;
    return [kind?omegaFollowupLabels[kind]||kind:step||'Prise enregistrée',
      action&&!action.attributed&&seen?`Commande voisine : ${seen}`:kind?step:''];
  }
  const omegaCell=(main,detail='')=>main?`${esc(main)}${detail?`<small>${esc(detail)}</small>`:''}`:detail?`<small>${esc(detail)}</small>`:'';
  function omegaAfterCell(sample) {
    if(!sample.after_return)return '';
    const next=sample.repass, {day,clock}=omegaMoment(next?.time);
    const label=[next?.id_alpha?`IdA ${next.id_alpha}`:'',day&&day!==omegaMoment(sample.time).day?`le ${day.slice(0,5)}`:'',clock?`à ${clock}`:''].filter(Boolean).join(' ');
    return `<span class='omega-after' style='--segment:${omegaAfterColor(sample.after_return)}'>${esc(omegaAfterText(omegaAfterCode(sample)))}</span>
      ${label?next.navigation_id?`<button type='button' class='trace-line' data-source-navigate='${esc(next.navigation_id)}' title='Afficher cette suite dans le viewer' disabled>${esc(label)}</button>`:`<small>${esc(label)}</small>`:''}`;
  }
  /* Colonnes utiles à chaque destination. Celles qui restent vides sont retirées. */
  function omegaColumns(key,rows,kinds) {
    const place=sample=>({PUTE:'Étagère ',PUTA:'Goulotte ',stock:'Goulotte '}[kinds.get(sample.line)]||'')+(sample.destination||'');
    const remarks=sample=>[...omegaBox(sample).remarks,sample.remesured?'Remesure validée':'',sample.plateau?'Quart de tour':''].filter(Boolean).join(' · ');
    const specific={
      stored:[['Rangée en','1fr',sample=>omegaCell(place(sample))]],
      returned:[['Motif relevé par l’Alpha','1.3fr',sample=>omegaCell(omegaBox(sample).motive)],['Produit','1.6fr',sample=>omegaCell(omegaBox(sample).product,omegaBox(sample).reference)]],
      unknown:[['Dernière action connue','1.7fr',sample=>omegaCell(...omegaLastAction(sample,kinds.get(sample.line)))]],
      omega_return:[['Avant le dépôt','1.3fr',sample=>omegaCell(new Set(kinds.values()).size>1&&kinds.has(sample.line)?omegaGroupLabel(key,kinds.get(sample.line)):'')]],
      ejected:[['Sortie','1fr',sample=>omegaCell(sample.destination)]],
      legacy_deposits:[['Déposée en','1fr',sample=>omegaCell(sample.destination)]],
    }[key]||[];
    return [...specific,
      ['Dimensions L × l × h','1.2fr',sample=>{const {size,weight}=omegaBox(sample);return size?`${size}${weight?` <em>${esc(weight)}</em>`:''}`:'';}],
      ['Suite','1.3fr',omegaAfterCell],
      ['Remarque','1.2fr',sample=>omegaCell(remarks(sample))],
    ].filter(([, ,cell])=>rows.some(cell));
  }
  function omegaCaseHtml(sample,columns,open) {
    const id=`omega-proof-${sample.line}`;
    return `<details name='omega-cases' class='omega-case' data-open='${id}' data-omega-case='${sample.line}' ${open.has(id)?'open':''}>
      <summary title='Voir le déroulé et les preuves'><time>${esc(omegaMoment(sample.time).clock||'—')}</time>
        <span><button type='button' class='omega-replay' data-source-navigate='omega-replay:${sample.line}' title='Rejouer dans le viewer, deux secondes avant la prise' disabled>IdA ${esc(sample.id_alpha)}</button></span>
        ${columns.map(([title,,cell])=>`<span data-label='${esc(title)}'>${cell(sample)||'<i>—</i>'}</span>`).join('')}</summary>
      <div class='omega-case-body'></div></details>`;
  }
  function omegaCaseBody(sample,chain) {
    const alpha=sample.alpha_proof||(sample.source_line?[{
      file:sample.file,line:sample.source_line,time:sample.time,label:'Prise enregistrée',navigation_id:sample.proof_navigation_id||sample.navigation_id,
    }]:[]);
    const action=sample.next_action;
    const heading=action?.kind==='end_of_trace'?'Dernière ligne avant la fin de la trace':
      action?.attributed?'Action suivante attribuée':'Commande suivante observée';
    return `<div class='omega-proof-columns'><section><h4>Déroulé dans Oméga</h4>${sample.proof?.length?omegaProofList(sample.proof,sample.time):'<p class="report-note">Aucune ligne Oméga rapprochée de cette prise.</p>'}
      ${action?`<h4 class='omega-next-heading'>${heading}</h4>${omegaProofList(action.evidence,sample.time)}`:''}</section>
      <section><h4>Côté Alpha</h4>${omegaProofList(alpha,sample.time)}${omegaMeasuresHtml(sample.repass?.measures)}</section></div>${chain?omegaChainHtml(chain):''}`;
  }
  function omegaMeasuresHtml(measures) {
    if(!measures)return '';
    const [before,after]=measures.map(([height,width,length,weight])=>`${length} × ${width} × ${height} mm${weight?`, ${number(weight)} g`:''}`);
    return `<p class='report-note omega-measures'><strong>Suite probable</strong>, d’après les mesures : ${esc(before)} avant le dépôt, ${esc(after)} au retour.</p>`;
  }
  function omegaChainHtml(steps) {
    return `<section class='omega-chain'><h4>Parcours de cette boîte · ${integer(steps.length)} étapes</h4>
      <p class='report-note'>${steps.some(step=>step.probable)?'Boîte suivie par son numéro de série ou, pour les étapes probables, par ses mesures.':
        'Boîte suivie par son code produit et son numéro de série.'}</p>
      <ol>${steps.map(step=>{
        const {day,clock}=omegaMoment(step.time);
        const detail=[step.category==='stored'?step.destination:'',step.id_alpha?`IdA ${step.id_alpha}`:'',step.probable?'probable':''].filter(Boolean).join(' · ');
        return `<li style='--segment:${omegaAfterColor(step.category)}'><details><summary><time title='${esc(day)}'>${esc(clock)}</time><strong>${esc(omegaStepLabels[step.category]||'Suite à vérifier')}</strong><span>${esc(detail)}</span></summary>
          ${omegaProofList([...(step.alpha_proof||[]),...(step.proof||[])],step.time)}</details></li>`;
      }).join('')}</ol></section>`;
  }
  /* Parcours retrouvés, indexés par la ligne Alpha de chacune de leurs prises. */
  function omegaChains(outcomes) {
    const chains=new Map();
    for(const {steps} of outcomes?.repasses?.chains||[])
      for(const step of steps)for(const proof of step.alpha_proof||[])chains.set(proof.alpha_line??proof.line,steps);
    return chains;
  }
  function omegaSamples(outcomes) {
    const groups=[...Object.values(outcomes?.destination_breakdowns||{}),outcomes?.unknown_followups||{}];
    return new Map([...Object.values(outcomes?.examples||{}),...groups.flatMap(kinds=>Object.values(kinds).map(family=>family.examples))]
      .flat().map(sample=>[sample.line,sample]));
  }
  function omegaFactsHtml(title,by,rows,total,filter) {
    return `<section class='omega-facts'><h4>${esc(title)}</h4>${rows.map(([value,label,count,color])=>
      `<button type='button' data-omega-by='${by}' data-omega-value='${esc(value)}' aria-pressed='${filter?.by===by&&filter.value===value}'>
        <span>${esc(label)}</span><b>${integer(count)}</b><small>${number(100*count/total)} %</small>
        <i style='--part:${100*count/total}%${color?`;--segment:${color}`:''}' aria-hidden='true'></i></button>`).join('')}</section>`;
  }
  const omegaTally=(rows,value,label,color=()=>'')=>{
    const totals=new Map();
    for(const row of rows)totals.set(value(row),(totals.get(value(row))||0)+1);
    return [...totals].sort((a,b)=>b[1]-a[1]).map(([code,count])=>[code,label(code),count,color(code)]);
  };
  const omegaAfterText=code=>code?.startsWith('probable:')?`${omegaAfterText(code.slice(9))}, probable`:
    omegaAfterLabels[code]||omegaLostLabels[code]||'Suite à vérifier';
  /* Trois groupes séparés : suites prouvées par la série, suites probables, puis raisons des suites manquantes. */
  function omegaAfterFacts(all,count,filter) {
    const lost=sample=>sample.after_return in omegaLostLabels;
    return [['Suite certaine, même numéro de série',sample=>!sample.after_probable&&!lost(sample)],
      ['Suite probable, mêmes mesures',sample=>sample.after_probable],['Suite non établie',lost]].map(([title,keep])=>{
      const rows=all.filter(keep);
      return rows.length?omegaFactsHtml(`${title} · ${integer(rows.length)}`,'after',
        omegaTally(rows,omegaAfterCode,code=>omegaAfterText(code.replace('probable:','')),code=>omegaAfterColor(code.replace('probable:',''))),count,filter):'';
    });
  }
  function omegaPickDistributionHtml(outcomes,sections,active,open,refused={},filter=null,page=0) {
    const {key,count,label,description}=active;
    const groups=omegaGroups(outcomes,key);
    const kinds=new Map(groups.flatMap(([kind,family])=>family.examples.map(sample=>[sample.line,kind])));
    const complete=groups.length>0&&groups.every(([,family])=>family.examples.length===family.count);
    const all=complete?groups.flatMap(([,family])=>family.examples).sort((a,b)=>b.line-a.line):
      outcomes.examples?.[key==='legacy_deposits'?'ejected':key]||[];
    const motive=sample=>omegaBox(sample).motive;
    const facts=[];
    if(key==='returned'&&complete){
      facts.push(omegaFactsHtml('Motif relevé par l’Alpha','motive',omegaTally(all,motive,code=>code),count,filter));
      facts.push(...omegaAfterFacts(all,count,filter));
    }
    if(groups.length>1)facts.push(omegaFactsHtml(omegaGroupTitles[key]||'Répartition','kind',
      groups.map(([kind,family])=>[kind,omegaGroupLabel(key,kind,family),family.count]),count,filter));
    const family=filter?.by==='kind'?groups.find(([kind])=>kind===filter.value)?.[1]:null;
    const rows=family?family.examples:!filter?all:
      all.filter(sample=>(filter.by==='motive'?motive(sample):omegaAfterCode(sample))===filter.value);
    const total=family?family.count:filter?rows.length:count;
    const filterLabel=!filter?'':filter.by==='kind'?omegaGroupLabel(key,filter.value,family):filter.by==='after'?omegaAfterText(filter.value):filter.value;
    const columns=omegaColumns(key,rows,kinds);
    const template=['76px','108px',...(columns.length?columns:[['','1fr']]).map(([,width])=>`minmax(0,${width})`),'12px'].join(' ');
    let day='';
    const segments=sections.filter(section=>section.count>0).map(section=>
      `<span style='--part:${100*section.count/outcomes.picks}%;--segment:${section.color}' class='${section===active?'is-selected':''}'></span>`).join('');
    const headline=omegaHeadlines[key][count===1?0:1];
    const listing=rows.length?`<section class='omega-list' aria-label='Liste des prises'>
        <header><h4>${esc(filterLabel||(rows.length<total?'Prises les plus récentes':'Toutes les prises'))} <span>${rows.length<total?`${integer(rows.length)} affichées sur ${integer(total)}`:integer(total)}</span></h4>
          ${filter?"<button type='button' class='small' data-omega-clear>Tout afficher</button>":''}</header>
        ${occurrencePage(rows,page,shown=>`<div class='omega-table' style='--omega-columns:${template}'>
          <div class='omega-columns' aria-hidden='true'><span>Heure</span><span>Boîte</span>${columns.map(([title])=>`<span>${esc(title)}</span>`).join('')}</div>
          ${shown.map(sample=>{
            const current=omegaMoment(sample.time).day, heading=current&&current!==day?`<p class='omega-day'>${esc(current)}</p>`:'';
            day=current||day;
            return heading+omegaCaseHtml(sample,columns,open);
          }).join('')}</div>`)}</section>`:count?'<p>Extraits indisponibles dans ce rapport.</p>':'';
    return `<div class='pick-distribution-strip omega-distribution-strip' aria-hidden='true'>${segments}</div>
      <section class='pick-distribution-detail' aria-label='${esc(label)}'>
        <header><h3>${integer(count)} ${headline}</h3><b>${number(100*count/outcomes.picks)} % des prises</b></header>
        <p>${esc(omegaPanelTexts[key]||description)}</p>
        ${refused[key]?`<p class='report-note host-refused'>${esc(key==='stored'?hostStoredText(refused[key]):hostUnknownText(refused[key]))}</p>`:''}
        ${key==='unknown'&&count&&!groups.length?"<p class='report-note'>Régénérez le rapport avec les traces Oméga pour voir les actions suivantes.</p>":''}
        ${key==='returned'&&count&&!groups.length?"<p class='report-note'>Régénérez le rapport avec les traces Oméga pour consulter tous les retours par scénario.</p>":''}
        ${key!=='stored'&&groups.length===1&&groups[0][0]!=='EMPTY'?`<p class='report-note'>${esc(omegaGroupTitles[key]||'Répartition')} : <strong>${esc(omegaGroupLabel(key,...groups[0]).replace(/^./,letter=>letter.toLowerCase()))}</strong>${count>1?' pour toutes ces prises':''}.</p>`:''}
        <div class='omega-detail ${facts.length?'has-facts':''}'>${facts.length?`<div class='omega-facts-list'>${facts.join('')}
          <p class='report-note'>Cliquez sur une ligne pour filtrer la liste.${key==='returned'&&all.some(sample=>sample.after_probable)?' Une suite est probable quand une seule boîte revient dans les 30 minutes avec les mêmes dimensions, sans poids, produit ni lot différent. Lors des essais, elle était juste 95 fois sur 100.':''}</p></div>`:''}${listing}</div></section>`;
  }
  function omegaTrackingHtml(outcomes,open) {
    return `<section class='section robot-picks omega-tracking' id='bilan-prises-robot' tabindex='-1' aria-labelledby='robot-picks-title'>
      <header class='robot-picks-heading'><h2 id='robot-picks-title'>Suivi Oméga</h2>${omegaSourcesHtml(outcomes,open)}</header>
      ${outcomes.covered?`<p class='report-note ${outcomes.covered<outcomes.picks?'omega-partial':''}'>${omegaCoverage(outcomes)}</p>
        <div class='pick-distribution'></div>`:`<p class='report-note'>${omegaNoMatches}</p>`}</section>`;
  }
  const baseDay = value => value.slice(8,10)+'/'+value.slice(5,7);
  const baseMoment = value => `${baseDay(value)} à ${value.slice(11,16)}`;
  const baseNote = sample => sample.note?`<small class='base-note'>${esc(sample.note)}</small>`:'';
  const baseLinesHtml = group => group.base_lines?.length?`<div class='base-lines'><h4>Base de l’Alpha</h4>${list(group.base_lines)}</div>`:'';
  const riseText = rise => `${integer(rise.count)} contre ${number(rise.mean,Number.isInteger(rise.mean)?0:1)} par jour en moyenne`;
  const baseState = base => base.error?`Base de l’Alpha non lue. ${base.error} Le diagnostic repose sur les traces seules.`:
    base.covered?'Diagnostic complété par la base de l’Alpha, sur la période des traces.':
    'La base de l’Alpha jointe ne couvre pas la période des traces. Le diagnostic repose sur les traces seules.';
  function baseRises(base) {
    const days=new Map();
    for(const rise of base.rises||[]){
      if(!days.has(rise.day))days.set(rise.day,[]);
      days.get(rise.day).push(rise);
    }
    return days;
  }
  function baseHintHtml(base) {
    if(!base)return '';
    const rises=[...baseRises(base)].map(([day,items])=>`<div class='base-rise'><strong>En hausse le ${baseDay(day)}</strong>${items.map(rise=>
      `<button type='button' class='small' data-priority='${esc(rise.group_id)}'>${esc(rise.title)}<small>${riseText(rise)}</small></button>`).join('')}</div>`).join('');
    return `<div class='base-hint'>${rises}<p class='muted'>${esc(baseState(base))}</p></div>`;
  }
  const hostStoredText = count => `${integer(count)} ${count===1?'boîte refusée par le HOST a été rangée':'boîtes refusées par le HOST ont été rangées'} quand même. Leur stock est à vérifier dans le logiciel de la pharmacie.`;
  const hostUnknownText = count => `${integer(count)} ${count===1?'boîte de ce groupe a été refusée':'boîtes de ce groupe ont été refusées'} par le HOST après la prise.`;
  function hostRefusedHtml(refused) {
    if(!refused)return '';
    return `<p class='report-note host-refused'><strong>${integer(refused.count)} ${refused.count===1?'prise refusée':'prises refusées'} ensuite par le HOST.</strong> ${refused.destinations?'':'Destination et stock à vérifier.'}
      <button type='button' class='small' data-priority='${esc(refused.group_id)}'>Voir les boîtes</button></p>`;
  }
  // Les boîtes perdues sur T3 ne sont pas des non-lectures : les anciens rapports ne les distinguent pas.
  const baseReadParts = base => {
    const split=base.lost_unread!=null, lost=base.lost_unread||0;
    return [[base.unread,`${base.unread===1?'boîte non lue':'boîtes non lues'}${split?' par CB1 et CB2':''}`],
      ...(lost?[[lost,`${lost===1?'perdue':'perdues'} sur T3/C5 puis non ${lost===1?'relue':'relues'} par CB2`]]:[]),
      [base.read,base.read===1?'lue':'lues']];
  };
  function cameraBaseHtml(base) {
    if(!base?.covered)return '';
    return `<div class='camera-base'><p>Base de l’Alpha : ${baseReadParts(base).map(([count,text])=>`<strong>${integer(count)}</strong> ${text}`).join(', ')}.</p>
      ${base.mode_text?`<p class='${base.mode_ok?'':'is-wrong'}'>${base.mode_ok?'✓':'⚠'} ${esc(base.mode_text)}</p>`:''}</div>`;
  }
  function cameraBaseRow(camera) {
    if(!camera)return '';
    return `<p class='muted'>Base : ${integer(camera.count)}${camera.last?` · dernière lecture le ${baseMoment(camera.last)}`:''}</p>${camera.mute?`<p class='camera-mute'>⚠ ${esc(camera.mute)}</p>`:''}`;
  }
  function baseDaysHtml(base) {
    const days=base?.days||[];
    if(days.length<2)return '';
    const facets=[{label:'Boîtes lues',values:days.map(day=>day.boxes)},{label:'Boîtes non lues',values:days.map(day=>day.unread)},
      ...(days.some(day=>day.lost)?[{label:'Boîtes perdues sur T3',values:days.map(day=>day.lost||0)}]:[]),
      ...(days.some(day=>day.loops)?[{label:'Boîtes refusées en boucle',values:days.map(day=>day.loops||0)}]:[])];
    const cameras=base.cameras.map((camera,index)=>({label:`Caméra ${camera.camera} / ${camera.reader}`,values:days.map(day=>day.cameras[index])}));
    const cameraMax=Math.max(1,...cameras.flatMap(facet=>facet.values));
    const facetHtml=({label,values},max,small)=>{
      const peak=values.indexOf(Math.max(...values));
      return `<figure class='base-facet${small?' is-small':''}'><figcaption><strong>${esc(label)}</strong><span>${values[peak]?`max ${integer(values[peak])} le ${baseDay(days[peak].day)}`:'aucune'}</span></figcaption>
        <div class='base-bars' role='img' aria-label='${esc(`${label} par jour, du ${baseDay(days[0].day)} au ${baseDay(days.at(-1).day)}, maximum ${values[peak]} le ${baseDay(days[peak].day)}`)}'>${values.map((value,index)=>
          `<span data-base-day='${index}' class='${days[index].traced?'is-traced':''}'><i style='height:${value?Math.max(2,100*value/max):0}%'></i></span>`).join('')}</div>
        <div class='base-axis' aria-hidden='true'><span>${baseDay(days[0].day)}</span><span>${baseDay(days.at(-1).day)}</span></div></figure>`;
    };
    const legend=days.every(day=>day.traced)?'':"<p class='base-legend'><i class='is-traced'></i>Jours des traces analysées<i></i>Autres jours, pour comparer</p>";
    return `<section class='section base-days' aria-labelledby='base-days-title'><h2 id='base-days-title'>Lectures jour par jour</h2>
      <p class='muted'>Base de l’Alpha, ${integer(days.length)} jours avec lecture. Les caméras partagent la même échelle.</p>${legend}
      <p class='base-readout' aria-live='polite'>Survoler un jour pour lire ses chiffres.</p>
      <div class='base-facets'>${facets.map(facet=>facetHtml(facet,Math.max(1,...facet.values),false)).join('')}</div>
      <div class='base-facets is-cameras'>${cameras.map(facet=>facetHtml(facet,cameraMax,true)).join('')}</div></section>`;
  }
  function connectBaseDays(section,base) {
    if(!section)return;
    const readout=section.querySelector('.base-readout');
    section.addEventListener('pointerover',event=>{
      const index=event.target.closest('[data-base-day]')?.dataset.baseDay;
      if(index==null)return;
      const day=base.days[index];
      section.querySelectorAll('.is-day').forEach(node=>node.classList.remove('is-day'));
      section.querySelectorAll(`[data-base-day='${index}']`).forEach(node=>node.classList.add('is-day'));
      readout.innerHTML=`<strong>${baseDay(day.day)}</strong> · ${integer(day.boxes)} lues · ${integer(day.unread)} non lues${day.lost?` · ${integer(day.lost)} perdues sur T3`:''}${day.loops?` · ${integer(day.loops)} refusées en boucle`:''} · ${base.cameras.map((camera,i)=>`caméra ${esc(camera.camera)} : ${integer(day.cameras[i])}`).join(' · ')}`;
    });
  }
  const basePdfText = group => (group.base_lines||[]).map(line=>'\nBase : '+line.replaceAll('…','...')).join('');
  function proofHtml(context,connected) {
    if(!context?.length)return 'Contexte indisponible.';
    return context.map(row=>`${row.navigation_id?`<button class='trace-line' data-source-navigate='${esc(row.navigation_id)}' ${connected?'':'disabled'} aria-label='Voir ${esc(row.source_label||`L.${row.line}`)} dans AlphaViewer'>${esc(row.source_label||`L.${row.line}`)}</button>`:esc(row.source_label||`L.${row.line}`)}  ${esc(row.text)}`).join('\n');
  }
  function seriesHtml(group,state) {
    return group.series.map((series,index)=>{
      const samples=group.examples.slice(series.example_start,series.example_start+series.example_count);
      const label=`${integer(samples.length)} exemple(s) présenté(s) · ${integer(series.count)} occurrence(s)`;
      return `<details class='incident-series' data-open='series-${esc(group.id)}-${index}'><summary><strong>${integer(series.count)} ${series.distinct_events?'demandes distinctes':'occurrence(s)'}</strong><span>${esc(series.start_time_str)} → ${esc(series.end_time_str)} · ${esc(series.duration)}</span><span class='muted'>${esc(series.source_name||'Source')} · L.${series.source_first_line||series.first_line} à L.${series.source_last_line||series.last_line} · ${label}</span></summary><p>${esc(series.summary)}</p>${samples.map(sample=>sampleHtml({...sample,detail:structuredProof(group.code)?sample.detail:''},state.connected,'',state.tolerances)).join('')}</details>`;
    }).join('');
  }
  function sampleHtml(sample,connected,axis='',tolerances) {
    const measured=Array.isArray(sample.measured),complete=measured&&fullMeasurement(sample),orientation=sample.code==='ORIENTATION';
    const line=measured?sample.display_line:sample.line;
    const available=measured?complete:Boolean(line);
    const measures=measured?`<div class='table-wrap'><table class='box-measurements'><thead><tr><th>Dimension</th><th>BdD</th><th>Mesure Alpha</th>${orientation?'':'<th>Écart</th>'}</tr></thead><tbody>${[['Longueur',2,'length'],['Largeur',0,'width'],['Hauteur',1,'height']].map(([label,i,name])=>`<tr class='${name===axis?'selected-axis':''}'><td>${label}</td><td>${sample.expected[i]} mm</td><td>${sample.measured[i]} mm</td>${orientation?'':`<td class='${Math.abs(sample.deltas[i])>(sample.tolerances_mm?.[name]??tolerances?.[name]??3)?'measure-bad':'measure-good'}'>${signed(sample.deltas[i])} mm</td>`}</tr>`).join('')}</tbody></table></div>${orientation?orientationMatchesHtml(sample):`<p class='muted'>Écart positif : mesure au-dessus de la BdD. Écart négatif : mesure en dessous.</p>`}`:`<p>${esc(sample.detail)}</p>`;
    return `<article class='sample'><div class='sample-head'><div><strong>${esc(sample.display_time_str||sample.time_str)}</strong><p class='muted'>${esc([sample.box,sample.barcode,sample.source_label].filter(Boolean).join(' · '))}</p>${baseNote(sample)}</div><button class='small' data-navigate='${esc(sample.id)}' ${axis?`data-navigate-axis='${axis}'`:''} ${available?'':'data-missing-source'} ${connected&&available?'':'disabled'}>${measured?'Voir la boîte mesurée dans AlphaViewer':'Voir dans AlphaViewer'}</button></div>${measured?`<p class='sample-state'>${complete?'État après les trois mesures : longueur, largeur et hauteur.':'État complet indisponible : régénérer le rapport depuis la trace.'}${sample.final===false?' Mesure antérieure, hors effectif final.':''}${sample.invalid?' Mesure invalide, exclue du bilan.':''}</p>`:''}${!orientation&&sample.rejected_dimensions?`<p>Produit identifié puis rejeté pour dimensions : ${esc(sample.current_reference)}</p>`:''}${measures}<details class='sample-technical' data-open='proof-${esc(sample.id)}'><summary>Sources et contexte technique</summary>${line?`<p class='muted'>État affiché : ${esc(sample.display_source_label||sample.source_label||`L.${line}`)}.</p>`:''}${sample.t4t?`<p>T4T (complément) : ${sample.t4t} mm ; diffT4 ${signed(sample.diff_t4)} mm.</p>`:''}${sample.sources?`<p>Sources : ${measured?`T4C ${esc(sample.source_labels?.length||`L.${sample.sources.length}`)} · C9 ${esc(sample.source_labels?.width||`L.${sample.sources.width}`)} · hauteur ${esc(sample.source_labels?.height||`L.${sample.sources.height}`)} · BdD ${esc(sample.source_labels?.bdd||`L.${sample.sources.bdd}`)} · identification ${esc(sample.source_labels?.identity||`L.${sample.sources.identity}`)}`:Object.entries(sample.sources).map(([label,line])=>`${esc(label)} ${esc(sample.source_labels?.[label]||`L.${line}`)}`).join(' · ')}.</p>`:''}<pre>${proofHtml(sample.context,connected)}</pre></details></article>`;
  }
  function sourcePeriodText(source) {
    return source?.dates_available===false?'Dates indisponibles — rechargez la trace':`${source?.start||''} → ${source?.end||''}`;
  }
  const healthColors={ok:'#287c50',warning:'#b57912',critical:'#bf3444',unavailable:'#929ca7'};
  function healthGeometry(axes,cx,cy,radius) {
    const unit=axes.map((axis,index)=>{const angle=-Math.PI/2+index*2*Math.PI/axes.length;return {x:Math.cos(angle),y:Math.sin(angle)};});
    const points=axes.map((axis,index)=>Number.isFinite(axis.value)&&axis.value>=0&&axis.value<=1?{x:cx+unit[index].x*radius*axis.value,y:cy+unit[index].y*radius*axis.value}:null);
    return {unit,points,complete:points.every(Boolean)};
  }
  function healthSvg(radar,selected) {
    const {unit,points,complete}=healthGeometry(radar.axes,210,185,104);
    const pairs=items=>items.map(point=>point.x.toFixed(2)+','+point.y.toFixed(2)).join(' ');
    const rings=[1/3,2/3,1].map(level=>'<polygon points="'+pairs(unit.map(p=>({x:210+p.x*104*level,y:185+p.y*104*level})))+'" fill="none" stroke="#d6dee6"/>').join('');
    const spokes=unit.map((p,index)=>'<line x1="210" y1="185" x2="'+(210+p.x*104)+'" y2="'+(185+p.y*104)+'" stroke="'+(points[index]?'#dce3e9':healthColors.unavailable)+'" '+(points[index]?'':'stroke-dasharray="4 4"')+'/>').join('');
    const shape=complete?'<polygon class="health-shape" points="'+pairs(points)+'" fill="#3986ad" fill-opacity=".13" stroke="#3986ad" stroke-width="2"/>':points.map((p,index)=>{const next=points[(index+1)%points.length];return p&&next?'<line x1="'+p.x+'" y1="'+p.y+'" x2="'+next.x+'" y2="'+next.y+'" stroke="#3986ad" stroke-width="2"/>':'';}).join('');
    const labels=radar.axes.map((axis,index)=>{
      const u=unit[index],x=210+u.x*133,y=185+u.y*133,anchor=u.x>.3?'start':u.x<-.3?'end':'middle';
      const hideRate=axis.hide_rate;
      const title=hideRate?axis.label:axis.label+' : '+healthMetric(axis);
      const words=axis.id==='motors'?['Comm.','moteurs']:
        axis.id==='good_picks'?[...(axis.display_lines||['Bonnes','prises']), ...(hideRate?[]:[healthMetric(axis)])]:axis.id==='alpha'&&radar.axes.length===7?['Carte','Alpha']:
        [axis.label+(axis.coverage==='partial'?' *':'')];
      if(hideRate&&axis.coverage==='partial')words[words.length-1]+=' *';
      const label='<text class="health-label" x="'+x+'" y="'+y+'" text-anchor="'+anchor+'" fill="'+axis.color+'" role="button" tabindex="0" data-health-axis="'+esc(axis.id)+'" aria-label="'+esc(title)+'">'+words.map((word,i)=>'<tspan x="'+x+'" dy="'+(i?15:0)+'">'+esc(word)+'</tspan>').join('')+'</text>';
      const p=points[index];
      return label+(p?'<circle class="health-point" data-health-axis="'+esc(axis.id)+'" data-value="'+axis.value+'" cx="'+p.x+'" cy="'+p.y+'" r="'+(selected===axis.id?6:4.5)+'" fill="'+axis.color+'" stroke="white" stroke-width="2"><title>'+esc(title)+'</title></circle>':'');
    }).join('');
    return '<svg class="health-svg" viewBox="0 0 420 365" role="group" aria-label="Bilan des domaines observés. Les domaines non calculés restent gris.">'+rings+spokes+shape+labels+'</svg>';
  }
  function healthMetric(axis) {
    if(!Number.isFinite(axis.value))return 'Non calculé';
    return axis.metric_kind==='frequency'?number(axis.rate,2)+' incident(s)/h':
      number(100*axis.rate,['success','rejections'].includes(axis.metric_kind)?1:2)+' %';
  }
  function omegaRejectMetric(data) {
    const before=data.before_robot_pick;
    if(!before?.available)return null;
    const metric={version:3,count:before.count,total:data.unknown?.total||data.confirmed_storage?.total||data.good_boxes?.total};
    return goodBoxValues(metric).ratio?metric:null;
  }
  function rejectionAxis(data) {
    const metric=omegaRejectMetric(data);
    if(!metric)return [];
    const rate=metric.count/metric.total,value=1-rate;
    const [low,high,t]=value<=.5?[[191,52,68],[181,121,18],value*2]:
      [[181,121,18],[40,124,80],(value-.5)*2];
    const color='#'+low.map((channel,i)=>Math.round(channel+(high[i]-channel)*t).toString(16).padStart(2,'0')).join('');
    const {subtotal,uncertain}=beforePickBreakdown(data.before_robot_pick);
    return [{id:'rejections',label:'Rejets',rate,value,color,metric_kind:'rejections',
      numerator:metric.count,denominator:metric.total,unit:'passages sans prise confirmée',
      population:'passages Alpha',coverage:'observed',groups:[],
      explanation:'Passages sans prise confirmée dans le bilan Alpha.',
      limits:[`${integer(subtotal)} refus, suppressions ou évacuations établis.`,
        `${integer(uncertain)} passages dont la suite reste à vérifier.`]}];
  }
  function reportRadar(data) {
    const radar=data.health_radar;
    return data.robot_outcomes&&radar?.version===2&&radar.axes?
      {...radar,axes:[...radar.axes.filter(axis=>!['good_picks','rejections'].includes(axis.id)),...rejectionAxis(data)]}:radar;
  }
  function healthHtml(data,state) {
    const radar=reportRadar(data);
    if(!radar)return '';
    if(radar.version!==2)return '<p class="health-legacy muted">Bilan d’impact : recharger la trace et régénérer le rapport.</p>';
    if(![6,7].includes(radar.axes?.length))return '';
    const selected=radar.axes.find(axis=>axis.id===state.healthAxis);
    const rejectLink=selected?.id==='rejections'?'<button type="button" data-health-rejection>Voir le détail des rejets</button>':'';
    const detail=selected?'<div class="health-detail" aria-live="polite"><button class="health-close" data-health-close aria-label="Fermer le résumé du bilan">×</button><h3>'+esc(selected.label)+' · '+esc(healthMetric(selected))+'</h3><p>'+esc(selected.explanation)+'</p><p>'+esc(selected.numerator==null?'Effectif indisponible':integer(selected.numerator)+' '+selected.unit)+' / '+esc(selected.denominator==null?'population indisponible':number(selected.denominator,2)+' '+selected.population)+'.</p>'+list(selected.limits)+'<div class="health-links">'+rejectLink+selected.groups.map(group=>'<button data-health-group="'+esc(group.id)+'"><span class="badge '+esc(group.severity)+'">'+esc({error:'Critique',warning:'Alerte',info:'Information'}[group.severity])+'</span> '+esc(group.title)+' →</button>').join('')+'</div></div>':'';
    return '<div class="health-overview" aria-label="'+esc(radar.title)+'"><strong class="health-caption">Bilan de l’Alpha</strong>'+healthSvg(radar,selected?.id)+'<p class="health-reading">Impact faible → fort<br>Extérieur → centre · gris : non calculé<br><span>Cliquer sur un axe pour le détail</span></p>'+detail+'</div>';
  }
  function arrangeReport(root,robotBilan,beforePick) {
    const priorities=root.querySelector('.priorities');
    priorities.insertAdjacentHTML('afterend',robotBilan+beforePick);
    const cameras=root.querySelector('.camera-sidebar');
    if(cameras){
      const overview=document.createElement('div');
      overview.className='report-overview';
      priorities.before(overview);
      overview.append(priorities,cameras);
    }
  }

  function diagnosticZone(group) {
    const zone=group.field_zone_label||group.family_label||'Autres diagnostics';
    const {belt,code}=group;
    if(['T2/C4','T3/C4','T2/C4/T3'].includes(zone)||
       ['CUBESTOP_C4_BLOCKED','T2-EA'].includes(code)||
       (belt==='T2'&&['-87','-88'].includes(code))||
       (belt==='T3'&&['-43','-46','-48'].includes(code))){
      return 'T2/C4/T3';
    }
    return zone;
  }

  function diagnosticHeadline(group) {
    let metric=group.affected_label||group.metric;
    if(group.code==='DemVidageComplet')metric=group.summary;
    else if(['diffT4','MOTOR_COMM'].includes(group.code))metric=group.metric;
    return String(metric??'').split(/ · | ; |\. /,1)[0];
  }

  function diagnosticsHtml(groups,state) {
    const current=groups.find(group=>group.id===state.diagnosticSelected)||groups[0];
    if(!current)return "<p class='empty'>Aucun diagnostic relevé.</p>";
    const zones=new Map();
    for(const group of groups){
      const zone=diagnosticZone(group);
      if(!zones.has(zone))zones.set(zone,[]);
      zones.get(zone).push(group);
    }
    const index=[...zones].map(([zone,items])=>`<section class='diagnostic-index-zone'>
      <h3>${esc(zone)}</h3>
      ${items.map(group=>`<button type='button' data-diagnostic-select='${esc(group.id)}' aria-pressed='${group===current}'>
        <span class='badge ${severity(group)}'>${esc(severityLabel(group))}</span>
        <strong>${esc(group.title)}</strong><small>${esc(diagnosticHeadline(group))}</small>
      </button>`).join('')}</section>`).join('');
    return `<div class='diagnostic-results'>
      <nav class='diagnostic-index' aria-label='Diagnostics par zone machine'>${index}</nav>
      <div class='diagnostic-pane'>${groupHtml(current,state)}</div>
    </div>`;
  }
  function mount(root, data) {
    const groups = (data.groups || []).filter(group=>!data.orientation_references || group.code!=='ORIENTATION');
    const outcomes=data.robot_outcomes;
    const cameraScenarios=data.alpha_qualified_picks?.camera_scenarios??data.before_robot_pick?.camera_scenarios;
    const alphaBreakdown=outcomes?null:alphaPassageBreakdown(data.alpha_qualified_picks,data.before_robot_pick);
    const alphaPickSummary=outcomes?null:data.alpha_qualified_picks?.pick_summary;
    const omegaSections=outcomes?.covered?omegaPickSections(outcomes):[];
    const pickChart=outcomes?pickChartHtml(omegaSections,outcomes.picks,'Prise par Oméga','prises Alpha'):
      alphaPickSummary?alphaPickChartHtml(data.alpha_qualified_picks,alphaBreakdown):'';
    const pickSections=outcomes?omegaSections:pickChart?alphaPickSections(data.alpha_qualified_picks,alphaBreakdown):[];
    const state = {pages:{},open:new Set(['measurements','camera']),connected:false,message:''};
    if(groups.length)state.open.add(groups[0].id);
    state.distributions=new Set();
    state.tolerances=data.measurements?.tolerances_mm;
    state.measurementSelection=null;
    state.healthAxis=null;
    state.connectionChecked=false;
    state.omegaFilters={};
    state.omegaPages={};
    const omegaChain=omegaChains(outcomes), omegaSample=omegaSamples(outcomes);
    state.orientations={probable:{page:0,barcode:''},uncertain:{page:0,barcode:''}};
    for(const category of data.orientation_categories||[])state.orientations[category.id]={page:0,barcode:''};
    state.measurementExamples=new Map((data.measurement_examples || []).map(sample=>[sample.id,sample]));
    const local = location.protocol==='http:' && location.hostname==='127.0.0.1' && /\/view\.html$/.test(location.pathname);
    const controller = new AbortController();
    let disposed = false;
    let pickView=null, pickSection=null;
    const pickReasons={};
    function renderPickDistribution(bilan) {
      const surface=bilan.querySelector('.pick-distribution');
      surface.querySelectorAll('details[data-open]').forEach(detail=>{
        if(detail.open)state.open.add(detail.dataset.open);
        else state.open.delete(detail.dataset.open);
      });
      const sections=pickSections.filter(({key,count})=>outcomes?count>0||key===pickSection:pickView==='full'||(pickView==='confirmed'?key!=='without':key===pickView));
      const active=sections.find(section=>section.key===pickSection)||sections[0];
      if(!active)return;
      pickSection=active.key;
      const choices=sections.map(({key,label,count,color})=>`<button type='button' data-pick-section='${key}' aria-pressed='${key===active.key}'>
        <span>${color?`<i style='--segment:${color}' aria-hidden='true'></i>`:''}${esc(label)}</span><b>${integer(count)}</b></button>`).join('');
      surface.dataset.tone=active.key;
      if(outcomes)surface.style.setProperty('--bar',active.color);
      surface.innerHTML=`<div class='pick-distribution-sections' role='group' aria-label='${outcomes?'Destinations des prises':'Issues des passages'}'>${choices}</div>
        ${outcomes?omegaPickDistributionHtml(outcomes,pickSections,active,state.open,data.host_refused?.destinations,
          state.omegaFilters[active.key],state.omegaPages[active.key]):
          alphaPickDistributionHtml(active,pickReasons[active.key],state.open,cameraScenariosHtml(cameraScenarios,state.open))}`;
      surface.querySelectorAll('details[data-alpha-detail][open]').forEach(detail=>showAlphaPage(detail,state.pages[detail.dataset.open]||0));
      surface.querySelectorAll('.omega-case[open]').forEach(showOmegaCase);
      surface.querySelectorAll('[data-source-navigate]').forEach(button=>button.disabled=!state.connected||button.hasAttribute('data-missing-source'));
    }
    function showPickBilan(view,navigate=false) {
      const bilan=root.querySelector('#bilan-prises-robot');
      if(!bilan)return;
      pickView=view==='uncovered'?'full':view;
      bilan.hidden=!pickView;
      bilan.dataset.pickView=pickView||'';
      root.querySelector('[data-pick-open]')?.setAttribute('aria-expanded',String(Boolean(pickView)));
      if(!pickView)return;
      if(navigate){state.omegaFilters={};state.omegaPages={};}
      if(navigate)pickSection=pickView==='full'?(outcomes?'stored':'withdrawn'):pickView==='confirmed'?'qualified':pickView;
      renderPickDistribution(bilan);
      if(!navigate)return;
      if(location.hash!==`#${bilan.id}`)location.hash=`#${bilan.id}`;
      bilan.scrollIntoView({block:'start'});
      bilan.focus({preventScroll:true});
    }
    function render() {
      const previousIndex=root.querySelector('.diagnostic-index');
      if(previousIndex)state.diagnosticIndexScroll=previousIndex.scrollTop;
      root.querySelectorAll('details[data-open]').forEach(node =>
        node.open ? state.open.add(node.dataset.open) : state.open.delete(node.dataset.open));
      const counts = data.counts || {};
      const source = data.source || {};
root.innerHTML = `<main class='report ${data.camera?.available?'has-sidebar':''}'><header class='hero'><div class='hero-top'><div class='hero-brand'><button type='button' class='brand-mark' data-copy-report title='Copier le rapport web comme fichier' aria-label='Copier le rapport web comme fichier'><svg viewBox='0 0 24 24' width='22' height='22' fill='none' stroke='currentColor' stroke-width='1.6'><path d='M4 18V6m4 12v-4m4 4V9m4 9V5m4 13v-7M3 21h18'/></svg></button><span class='eyebrow'>TraceAlphaViewer</span></div><p class='status' role='status' hidden></p></div><div class='hero-title'><h1>Rapport d’analyse Alpha</h1>${identityHtml(source.identity)}</div><div class='hero-footer'><div class='hero-meta'><div class='meta-item hero-file'><span>Trace analysée</span><strong class='source-name'>${esc(source.name||'Trace analysée')}</strong></div><div class='meta-item hero-period'><span>Période observée</span><strong>${esc(sourcePeriodText(source))}</strong></div><div class='meta-item hero-duration'><span>Durée</span><strong>${esc(source.duration)}</strong></div></div><button class='primary' data-pdf><svg aria-hidden='true' viewBox='0 0 24 24' width='20' height='20' fill='none' stroke='currentColor' stroke-width='1.7'><path d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/><path d='M14 2v6h6M12 11v7m-3-3 3 3 3-3'/></svg>Exporter PDF</button></div></header><div class='report-layout ${data.camera?.available?'has-camera':''}'><div class='report-content'><section class='section priorities'><div class='priority-heading'><div class='section-heading'><span class='eyebrow'>Synthèse terrain</span><h2>À vérifier en premier</h2><div class='priority-totals'><span><b>${counts.error||0}</b> problèmes critiques</span><span><b>${counts.warning||0}</b> alertes</span><span><b>${integer(counts.analyzed_boxes)}</b> boîtes observées</span></div></div>${unknownCounter(data.unknown)}</div><p class='priority-intro'>${esc(data.verdict?.text)}</p><div class='priority-grid'>${(data.priority||[]).slice(0,3).map((group,i)=>`<button data-priority='${esc(group.id)}'><span class='priority-number'>${i+1}</span><span class='badge ${severity(group)}'>${esc(severityLabel(group))}</span><strong>${esc(group.title)}</strong><span>${group.priority_lines?group.priority_lines.map(esc).join('<br>'):esc(group.field_explanation||group.impact)}</span><span class='priority-action'><b>Premier contrôle</b><br>${esc(action(group))}</span></button>`).join('')||'<p>Aucun problème prioritaire détecté.</p>'}</div></section><details class='section' data-open='measurements' ${state.open.has('measurements')?'open':''}><summary>Bilan des mesures de la trace <span class='muted'>Longueur · Largeur · Hauteur</span></summary>${measurementHtml(data.measurements,data,state)}</details>${orientationHtml(data,state)}<section class='diagnostic-list'><h2>Tous les diagnostics</h2>${diagnosticsHtml(groups,state)}</section>${baseDaysHtml(data.alpha_database)}</div>${data.camera?.available?`<aside class='camera-sidebar' aria-label='Lecture des caméras'>${cameraHtml(data.camera,state.open.has('camera'),groups,data.alpha_database)}</aside>`:''}</div><p class='footer'>Les constats proviennent de la trace. Les causes et pistes de réglage restent à confirmer sur la machine. Généré le ${esc(data.generated_at)}.</p></main>`;
      root.querySelectorAll('details[data-open]').forEach(node=>node.open=state.open.has(node.dataset.open));
      const currentIndex=root.querySelector('.diagnostic-index');
      if(currentIndex)currentIndex.scrollTop=state.diagnosticIndexScroll||0;
      const health=healthHtml(data,state);
      {
        const heading=root.querySelector('.priority-heading');
      let unknown=heading.querySelector('.unknown-counter');
      const cameraHeader=outcomes&&root.querySelector('.camera-panel > summary');
      if(cameraHeader&&unknown){
        unknown.remove();
        unknown=null;
        cameraHeader.insertAdjacentHTML('beforeend',unknownCounter(data.unknown,true));
      }
        const qualified=data.alpha_qualified_picks;
        const compact=Boolean(outcomes||qualified||data.alpha_storage_estimate);
        const metric=outcomes?(data.confirmed_storage||unavailableStorage):alphaPickSummary?
          alphaPickMetric(alphaPickSummary,'confirmed'):qualified||data.alpha_storage_estimate||data.good_boxes;
        const {ratio}=goodBoxValues(metric);
        const rejectMetric=alphaPickSummary?alphaPickMetric(alphaPickSummary,'without'):outcomes?omegaRejectMetric(data):null;
        const sharedTotal=!outcomes&&metric?.total>0&&metric.total===data.unknown?.total&&Boolean(ratio)&&
          (!rejectMetric||rejectMetric.total===metric.total);
        const boxCounters=document.createElement('section');
        boxCounters.className='box-counters'+(compact?' has-compact-metric':'');
        if(outcomes)boxCounters.classList.add('omega-reject-only');
        if(!outcomes&&rejectMetric&&unknown)boxCounters.classList.add('has-pick-summary');
        boxCounters.setAttribute('aria-label','Bilan des passages');
        boxCounters.innerHTML=`${sharedTotal?`<span class='counter-population'>${integer(metric.total)} passages</span>`:''}<div class='counter-grid'></div>`;
        const counterGrid=boxCounters.querySelector('.counter-grid');
        if(unknown){
          const count=unknown.querySelector('.unknown-values');
          if(sharedTotal&&count)count.textContent=integer(data.unknown.count);
          counterGrid.append(unknown);
        }
        const label=outcomes?'Rangé':alphaPickSummary?'Prise':qualified?'Prises qualifiées':
          data.alpha_storage_estimate?'Rangement estimé':'Bonnes prises';
        counterGrid.insertAdjacentHTML('beforeend',passageCounter(metric,label,{
          sharedTotal,compact,href:ratio||outcomes?'#bilan-prises-robot':'',
        }));
        if(rejectMetric)counterGrid.insertAdjacentHTML('beforeend',passageCounter(
          rejectMetric,'Rejet',{
            sharedTotal,compact,href:outcomes?'#bilan-sans-prise':alphaBreakdown?.without!=null?
              (pickChart?'#bilan-prises-robot':'#bilan-sans-prise'):'',variant:'no-pick-counter',
          }));
        if(counterGrid.childElementCount)heading.append(boxCounters);
        const section=root.querySelector('.priorities');
        const robotBilan=outcomes?omegaTrackingHtml(outcomes,state.open):
          qualified?alphaStorageHtml(qualified,state.open,true,alphaBreakdown,Boolean(pickChart),cameraScenariosHtml(cameraScenarios,state.open)):
          data.alpha_storage_estimate?alphaStorageHtml(data.alpha_storage_estimate,state.open):
          robotPickHtml(data.good_boxes,data.robot_pick_breakdown,data.robot_pick_examples,state.open);
        arrangeReport(root,robotBilan,alphaBreakdown?'':beforePickHtml(data.before_robot_pick,state.open,false,cameraScenariosHtml(cameraScenarios,state.open)));
        const grid=section.querySelector('.priority-grid');
        grid.classList.toggle('has-health',data.health_radar?.version===2&&Boolean(health));
        const empty=grid.querySelector(':scope > p');if(empty)grid.insertAdjacentElement('beforebegin',empty);
        if(pickChart){
          grid.style.setProperty('--priority-diagnostic-count',Math.max(1,grid.children.length));
          grid.classList.add('has-pick-chart');
          grid.insertAdjacentHTML('beforeend',`<div class='priority-visuals'>${health}${pickChart}</div>`);
          const bilan=root.querySelector('#bilan-prises-robot');
          bilan.querySelector('.robot-picks-heading').insertAdjacentHTML('beforeend',"<button type='button' class='small' data-pick-bilan-close>Fermer</button>");
          showPickBilan(pickView);
          connectPickChart(grid.querySelector('.pick-chart'),view=>showPickBilan(view,true));
        }else if(health)grid.insertAdjacentHTML('beforeend',health);
        const count=Math.max(1,grid.children.length);
        grid.style.setProperty('--priority-count',count);
        grid.style.setProperty('--priority-tablet-count',Math.min(2,count));
        const detail=grid.querySelector('.health-detail');if(detail)grid.insertAdjacentElement('afterend',detail);
      }
      root.querySelectorAll('details[data-alpha-detail][open]').forEach(detail=>showAlphaPage(detail,state.pages[detail.dataset.open]||0));
      root.querySelector('.priority-intro').insertAdjacentHTML('afterend',baseHintHtml(data.alpha_database));
      root.querySelector('#bilan-prises-robot .robot-picks-heading')?.insertAdjacentHTML('afterend',hostRefusedHtml(data.host_refused));
      connectBaseDays(root.querySelector('.base-days'),data.alpha_database);
      renderRobotAlert();
      refreshStatus();
    }
    function renderRobotAlert() {
      const group=groups.find(item=>item.code==='DemVidageComplet');
      if(!criticalRobot(group))return;
      if((data.priority||[]).slice(0,3).some(item=>item.code==='DemVidageComplet'))return;
      root.querySelector('.priority-intro')?.insertAdjacentHTML('beforebegin',`<button class='robot-drain-alert ${severity(group)}' data-priority='${esc(group.id)}'><strong>Vidage complet T5 demandé par le robot · ${esc(severityLabel(group))}</strong><span class='robot-total'>${esc(group.summary)}</span><span>${esc(group.trace_period||'Dates indisponibles ; rechargez la trace.')}</span><span>Voir le détail par jour →</span></button>`);
    }
    function refreshStatus() {
      root.querySelectorAll('[data-navigate],[data-source-navigate]').forEach(button => button.disabled=!state.connected || button.hasAttribute('data-missing-source'));
      const label = root.querySelector('.status');
      if(label){
        label.textContent=state.message||(state.connectionChecked&&!state.connected&&local?'La trace source est fermée ou la liaison est indisponible.':'');
        label.hidden=!label.textContent;
      }
      root.dataset.connected=String(state.connected);
    }
    async function status() {
      if(!local || disposed) return;
      try { const response=await fetch('status',{signal:controller.signal}); state.connected=response.ok && (await response.json()).connected; }
      catch { state.connected=false; }
      state.connectionChecked=true;
      if(!disposed) refreshStatus();
    }
    async function navigateSample(id,axis) {
      const sample=state.measurementExamples.get(id);
      if(!id || ((axis || sample?.code==='ORIENTATION') && !fullMeasurement(sample||{}))) {
        state.message='État complet indisponible. Rouvrir la trace et régénérer le rapport pour afficher les trois mesures.';refreshStatus();return;
      }
      if(!local || !state.connected) {
        state.message='Le détail reste consultable ; la trace source est fermée ou la liaison avec AlphaViewer est indisponible.';refreshStatus();return;
      }
      state.message='Recherche de cet exemple dans AlphaViewer…';refreshStatus();
      try {
        const response=await fetch('navigate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sample_id:id,...(axis?{axis}:{})}),signal:controller.signal});
        const result=await response.json();
        state.message=result.ok?`AlphaViewer positionné à la ligne ${result.line}.`:(result.error || 'Navigation indisponible.');
      } catch {state.message='La trace source est fermée ou remplacée. Rouvrir le rapport depuis la bonne trace.';state.connected=false;}
      if(!disposed)refreshStatus();
    }
    function showAlphaPage(detail,page) {
      const list=detail.querySelector(':scope > .alpha-subgroup-content > [data-alpha-list]');
      if(!list)return;
      const metric=detail.dataset.alphaParent==='camera_scenarios'?
        {details:{camera_scenarios:cameraScenarios}}:
        detail.closest('.before-pick')?data.before_robot_pick:
        alphaBreakdown?.withdrawn||data.alpha_qualified_picks||data.alpha_storage_estimate;
      const group=metric.details[detail.dataset.alphaParent][detail.dataset.alphaDetail];
      list.innerHTML=alphaOccurrencePage(group,page,detail.dataset.alphaDetail);
      list.querySelectorAll('[data-source-navigate]').forEach(button=>button.disabled=!state.connected);
    }
    function showOmegaCase(detail) {
      const body=detail.querySelector('.omega-case-body'), line=Number(detail.dataset.omegaCase);
      if(body.firstChild)return;
      body.innerHTML=omegaCaseBody(omegaSample.get(line),omegaChain.get(line));
      body.querySelectorAll('[data-source-navigate]').forEach(button=>button.disabled=!state.connected);
    }
    function openAlphaDetail(event) {
      const detail=event.target;
      if(detail.open&&detail.hasAttribute('data-omega-case'))showOmegaCase(detail);
      if(detail.open&&detail.hasAttribute('data-alpha-detail')&&!detail.querySelector(':scope > .alpha-subgroup-content > [data-alpha-list]')?.firstChild){
        showAlphaPage(detail,state.pages[detail.dataset.open]||0);
      }
    }
    function openDiagnostic(id) {
      if(!groups.some(group=>group.id===id))return null;
      state.diagnosticSelected=id;
      render();
      const card=[...root.querySelectorAll('details[data-group]')].find(node=>node.dataset.group===id);
      if(card){
        const nav=root.querySelector('.diagnostic-index');
        const selected=nav?.querySelector('[aria-pressed=true]');
        if(selected){
          const scrollArea=nav.getBoundingClientRect();
          const item=selected.getBoundingClientRect();
          if(item.top<scrollArea.top)nav.scrollTop+=item.top-scrollArea.top;
          else if(item.bottom>scrollArea.bottom)nav.scrollTop+=item.bottom-scrollArea.bottom;
        }
        card.open=true;
        card.scrollIntoView({behavior:'smooth',block:'start'});
      }
      return card;
    }

    async function click(event) {
      if(event.target.closest('[data-pick-bilan-close]')){
        showPickBilan(null);
        root.querySelector('[data-pick-open]').focus();
        return;
      }
      const noPick=event.target.closest('a.no-pick-counter');
      if(pickChart&&(event.target.closest('a.good-box-counter')||(noPick&&!outcomes))){
        event.preventDefault();
        showPickBilan(outcomes?'stored':noPick?'without':'confirmed',true);
        return;
      }
      const pickButton=event.target.closest('[data-pick-section],[data-pick-reason]');
      if(pickButton){
        if(pickButton.getAttribute('aria-pressed')==='true')return;
        const bilan=pickButton.closest('#bilan-prises-robot');
        const {pickSection:section,pickReason:reason}=pickButton.dataset;
        if(section)pickSection=section;
        else pickReasons[pickSection]=reason;
        renderPickDistribution(bilan);
        bilan.querySelector(section?'[data-pick-section][aria-pressed=true]':'[data-pick-reason][aria-pressed=true]')?.focus({preventScroll:true});
        return;
      }
      const health=event.target.closest('[data-health-axis]');
      if(noPick||event.target.closest('[data-health-rejection]')){
        const target=root.querySelector('#bilan-sans-prise');
        if(target){
          event.preventDefault();
          target.open=true;
          if(location.hash!=='#bilan-sans-prise')location.hash='bilan-sans-prise';
          target.scrollIntoView({block:'start'});
          target.querySelector('summary').focus({preventScroll:true});
        }
        return;
      }
      if(event.target.closest('a.good-box-counter')||health?.dataset.healthAxis==='good_picks'){
        const target=root.querySelector('#bilan-prises-robot');
        if(target){
          event.preventDefault();
          const confirmed=alphaPickSummary&&target.querySelector('[data-open=alpha-confirmed]');
          if(confirmed)confirmed.open=true;
          if(location.hash!=='#bilan-prises-robot')location.hash='bilan-prises-robot';
          target.scrollIntoView({block:'start'});
          target.focus({preventScroll:true});
        }
        return;
      }
      if(health){const axis=health.dataset.healthAxis;state.healthAxis=state.healthAxis===axis?null:axis;render();root.querySelector('.health-label[data-health-axis="'+axis+'"]')?.focus({preventScroll:true});return;}
      if(event.target.closest('[data-health-close]')){const axis=state.healthAxis;state.healthAxis=null;render();root.querySelector('.health-label[data-health-axis="'+axis+'"]')?.focus({preventScroll:true});return;}
      const button=event.target.closest('button'); if(!button) return;
      if(button.dataset.diagnosticSelect){
        const id=button.dataset.diagnosticSelect;
        state.diagnosticSelected=id;
        render();
        root.querySelector('.diagnostic-pane > details').open=true;
        root.querySelector('.diagnostic-index [aria-pressed=true]')?.focus({preventScroll:true});
        return;
      }
      if(button.dataset.omegaBy||button.hasAttribute('data-omega-clear')){
        const {omegaBy:by,omegaValue:value}=button.dataset;
        state.omegaFilters[pickSection]=by&&button.getAttribute('aria-pressed')!=='true'?{by,value}:null;
        state.omegaPages[pickSection]=0;
        const bilan=button.closest('#bilan-prises-robot');
        renderPickDistribution(bilan);
        (by?[...bilan.querySelectorAll('[data-omega-by]')].find(item=>item.dataset.omegaBy===by&&item.dataset.omegaValue===value):
          bilan.querySelector('[data-omega-by]'))?.focus({preventScroll:true});
        return;
      }
      if(button.hasAttribute('data-alpha-page')&&button.closest('.omega-list')){
        const bilan=button.closest('#bilan-prises-robot');
        state.omegaPages[pickSection]=Number(button.dataset.alphaPage);
        renderPickDistribution(bilan);
        (bilan.querySelector(`.omega-list [data-alpha-direction='${button.dataset.alphaDirection}']:not(:disabled)`)||
          bilan.querySelector('.omega-list [data-alpha-direction]:not(:disabled)'))?.focus({preventScroll:true});
        return;
      }
      if(button.hasAttribute('data-alpha-page')){
        const detail=button.closest('[data-alpha-detail]'), page=Number(button.dataset.alphaPage);
        state.pages[detail.dataset.open]=page;
        showAlphaPage(detail,page);
        const focus=detail.querySelector(`[data-alpha-direction='${button.dataset.alphaDirection}']:not(:disabled)`)||detail.querySelector('summary');
        focus?.focus({preventScroll:true});
        return;
      }
      if(button.dataset.healthGroup){
        if(openDiagnostic(button.dataset.healthGroup))return;
        const target=root.querySelector('[data-open="'+(state.healthAxis==='camera'?'camera':'measurements')+'"]');
        if(target){target.open=true;target.scrollIntoView({behavior:'smooth',block:'start'});}return;
      }
      if(button.hasAttribute('data-pdf')) {downloadPdf(data);return;}
      if(button.hasAttribute('data-copy-report')) {
        if(!local || !state.connected){state.message='Pour copier le fichier, ouvrez le rapport depuis le viewer actif.';refreshStatus();return;}
        button.disabled=true;
        try {
          const response=await fetch('copy-report',{method:'POST',signal:controller.signal});
          const result=await response.json();
          state.message=response.ok&&result.ok?'Rapport web copié. Collez-le dans le dossier du client avec Ctrl+V.':(result.error||'Copie impossible ; réessayez.');
        } catch {state.message='Copie impossible. Rouvrez le rapport depuis le viewer actif.';}
        if(!disposed){button.disabled=false;refreshStatus();}
        return;
      }
      if(button.dataset.distributionAxis){const axis=button.dataset.distributionAxis;state.distributions.has(axis)?state.distributions.delete(axis):state.distributions.add(axis);render();root.querySelector(`[data-distribution-axis='${axis}']`)?.focus({preventScroll:true});return;}
      if(button.dataset.orientationBarcode){const kind=button.dataset.orientationKind,row=data.orientation_references?.[kind]?.find(row=>row.barcode===button.dataset.orientationBarcode);state.orientations[kind]={page:0,barcode:button.dataset.orientationBarcode};{const detail=kind==='probable'?root.querySelector('.orientation-all'):root.querySelector(`[data-orientation-category='${kind}']`);if(detail)detail.open=true;}render();await navigateSample(row?.navigation_sample_id);return;}
      if(button.hasAttribute('data-orientation-back')){state.orientations[button.dataset.orientationKind]={page:0,barcode:''};render();return;}
      if(button.hasAttribute('data-orientation-page')){state.orientations[button.dataset.orientationKind].page=Number(button.dataset.orientationPage);render();return;}
      if(button.dataset.measureAxis){state.measurementSelection={axis:button.dataset.measureAxis,side:button.dataset.measureSide,page:0,barcode:''};render();root.querySelector('.measurement-reference-list')?.scrollIntoView({block:'nearest'});return;}
      if(button.hasAttribute('data-measure-close')){state.measurementSelection=null;render();return;}
      if(button.hasAttribute('data-measure-back')){state.measurementSelection.barcode='';state.measurementSelection.page=0;render();return;}
      if(button.dataset.measureBarcode){
        const {axis,side}=state.measurementSelection;
        const row=data.measurement_references?.[axis]?.[side]?.find(item=>item.barcode===button.dataset.measureBarcode);
        state.measurementSelection.barcode=button.dataset.measureBarcode;state.measurementSelection.page=0;render();
        if(side==='under'||side==='over')await navigateSample(row?.navigation_sample_id,axis);
        return;
      }
      if(button.hasAttribute('data-measure-rare-page')){state.measurementSelection.rarePage=Number(button.dataset.measureRarePage);render();return;}
      if(button.hasAttribute('data-measure-page')){state.measurementSelection.page=Number(button.dataset.measurePage);render();return;}
      if(button.dataset.navigate) {
        await navigateSample(button.dataset.navigate,button.dataset.navigateAxis);
        return;
      }
      if(button.dataset.sourceNavigate){await navigateSample(button.dataset.sourceNavigate);return;}
      if(button.dataset.priority) {
        openDiagnostic(button.dataset.priority);
        return;
      }
      if(button.dataset.pageGroup) {state.pages[button.dataset.pageGroup]=Number(button.dataset.page);render();}
    }
    root.addEventListener('click',click);
    root.addEventListener('toggle',openAlphaDetail,{capture:true,signal:controller.signal});
    root.addEventListener('keydown',event=>{
      if(event.target.matches('.health-label')&&['Enter',' '].includes(event.key)){
        event.preventDefault();event.target.dispatchEvent(new MouseEvent('click',{bubbles:true}));
      }
    },{signal:controller.signal});
    render();status();const timer=setInterval(status,10000);
    return ()=>{disposed=true;controller.abort();clearInterval(timer);root.removeEventListener('click',click);};
  }
  function orientationRowsHtml(data,state,kind,preview=false,previewRows=null) {
    const rows=previewRows||data.orientation_references?.[kind]||[],selection=state.orientations[kind];
    const row=rows.find(row=>row.barcode===selection.barcode);
    const items=selection.barcode?(row?.sample_ids||[]).map(id=>state.measurementExamples.get(id)).filter(Boolean):rows;
    const visible=preview?rows.slice(0,4):items.slice(selection.page*25,(selection.page+1)*25);
    const content=!preview&&selection.barcode?`<div class='product-heading'><div><h3>${esc(row?.name||'Produit identifié')}</h3><p>Référence ${esc(selection.barcode)} · ${row?.count}/${row?.total} boîtes exploitables de ce produit (${number(row?.percent)} %).</p></div><button data-orientation-back data-orientation-kind='${kind}'>Retour aux références</button></div><div class='orientation-proofs'>${visible.map(sample=>sampleHtml(sample,state.connected,'',state.tolerances)).join('')}</div>`:`<div class='table-wrap'><table><thead><tr><th>Produit / référence</th><th>Boîtes concernées</th><th>Part de ce produit</th></tr></thead><tbody>${visible.map(row=>`<tr><td><strong>${esc(row.name||'Produit identifié')}</strong>${preview&&data.orientation_categories?.length?`<small class='orientation-tag'>${esc(data.orientation_categories.find(item=>item.id===row.orientation_category)?.label||'À confirmer')}</small>`:''}<br><button class='reference-link' data-orientation-kind='${preview?(row.orientation_category||kind):kind}' data-orientation-barcode='${esc(row.barcode)}'>${esc(row.barcode)}</button>${row.variant_count>1?'<p class=variant-note>Plusieurs variantes BdD ; comparaison propre à chaque boîte.</p>':''}</td><td>${row.count} sur ${row.total}</td><td>${number(row.percent)} %</td></tr>`).join('')}</tbody></table></div>`;
    if(!items.length)return '<p>Aucune boîte concernée avec les trois sources de mesure disponibles.</p>';
    if(preview)return content;
    return content+`<div class='pagination'><button class='small' data-orientation-kind='${kind}' data-orientation-page='${selection.page-1}' ${selection.page===0?'disabled':''}>Précédents</button><span>Page ${selection.page+1}/${Math.ceil(items.length/25)} · ${items.length} ${selection.barcode?'boîtes':'produits'}</span><button class='small' data-orientation-kind='${kind}' data-orientation-page='${selection.page+1}' ${(selection.page+1)*25>=items.length?'disabled':''}>Suivants</button></div>`;
  }
  function orientationHtml(data,state) {
    if(!data.orientation_references)return '';
    if(data.orientation_categories?.length)return categorizedOrientationHtml(data,state);
    const probable=data.orientation_references.probable||[],uncertain=data.orientation_references.uncertain||[];
    const count=rows=>rows.reduce((sum,row)=>sum+row.count,0);
    return `<section class='section orientations' id='orientations'><h2>Boîtes dans le mauvais sens</h2><p><strong>Orientation probable d’après les dimensions</strong> · ${count(probable)} boîtes, ${probable.length} produits distincts.</p><p class='muted'>Le sens physique reste à vérifier. Cliquer sur une référence rejoint sa première boîte concernée après les trois mesures.</p><div class='orientation-preview'>${orientationRowsHtml(data,state,'probable',true)}</div><details class='orientation-all' data-open='orientation-all'><summary>Voir le détail et toutes les références (${probable.length})</summary><p class='muted'>Une permutation des dimensions BdD explique mieux les trois mesures. Toutes les références sont conservées, même les cas rares ; ces boîtes restent exclues des défauts de mesure. Chaque proportion porte sur les cycles exploitables du produit avant exclusion des orientations.</p><div data-orientation-list='probable'>${orientationRowsHtml(data,state,'probable')}</div></details><details class='orientation-uncertain' data-open='orientation-uncertain'><summary>Orientations indécidables · ${count(uncertain)} boîtes, ${uncertain.length} produits distincts</summary><p>Le sens normal et une autre orientation obtiennent le même score. Ces cas sont exclus du bilan de mesure, sans être classés comme des boîtes dans le mauvais sens.</p><div data-orientation-list='uncertain'>${orientationRowsHtml(data,state,'uncertain')}</div></details></section>`;
  }
  function refusedDimensionsHtml(data) {
    const group=(data.groups||[]).find(group=>group.code==='DIMENSIONS_REFUSED'),metrics=group?.metrics,count=metrics?.kinds?.on_edge;
    if(!count)return '';
    return `<p class='report-note host-refused'><strong>${integer(count)} des ${integer(metrics.refusal_count)} refus de l’Alpha pour dimensions incohérentes</strong> ${count===1?'vient':'viennent'} de boîtes probablement sur la tranche.
      <button type='button' class='small' data-priority='${esc(group.id)}'>Voir les refus</button></p>`;
  }
  function categorizedOrientationHtml(data,state) {
    const categories=data.orientation_categories,refs=data.orientation_references;
    const rows=categories.flatMap(category=>refs[category.id]||[]).sort((a,b)=>b.count-a.count||b.percent-a.percent||a.orientation_category.localeCompare(b.orientation_category)||a.barcode.localeCompare(b.barcode));
    const count=items=>items.reduce((sum,row)=>sum+row.count,0);
    const blocks=categories.map(category=>{
      const items=refs[category.id]||[];
      return `<details class='orientation-category' data-orientation-category='${esc(category.id)}' data-open='orientation-category-${esc(category.id)}'><summary><strong>${esc(category.label)}</strong><span>${count(items)} boîtes · ${items.length} références</span></summary><p>${esc(category.hypothesis)}</p><div class='orientation-checks'><h4>Contrôles conseillés</h4>${list(category.checks)}</div><div data-orientation-list='${esc(category.id)}'>${orientationRowsHtml(data,state,category.id)}</div></details>`;
    }).join('');
    const uncertain=refs.uncertain||[];
    return `<section class='section orientations' id='orientations'><h2>Boîtes dans le mauvais sens</h2><p><strong>Orientation probable d’après les dimensions</strong> · ${count(rows)} boîtes, ${new Set(rows.map(row=>row.barcode)).size} produits distincts.</p><p class='muted'>Chaque boîte appartient à une seule catégorie. Le sens physique et le moment d’un éventuel retournement restent à confirmer.</p>${refusedDimensionsHtml(data)}<div class='orientation-preview'>${orientationRowsHtml(data,state,'probable',true,rows)}</div>${blocks}<details class='orientation-uncertain' data-orientation-category='uncertain' data-open='orientation-uncertain'><summary>Orientations indécidables · ${count(uncertain)} boîtes, ${uncertain.length} produits distincts</summary><p>Le sens normal et une autre orientation obtiennent le même score. Ces cas restent séparés des orientations probables.</p><div data-orientation-list='uncertain'>${orientationRowsHtml(data,state,'uncertain')}</div></details><p class='muted'>Les proportions portent sur les cycles exploitables de chaque produit avant exclusion des orientations. Toutes les références sont conservées ; ces boîtes restent exclues des défauts de mesure.</p></section>`;
  }
  function decodingLabel(camera, reader) {
    const counts=camera?.decoding_distribution;
    if(!counts?.available || counts.version!==1)return 'Régénérer le rapport';
    if(!counts.total)return 'Aucune boîte décodée';
    return `${integer(counts[reader])} / ${integer(counts.total)} · ${number(100*counts[reader]/counts.total)} %`;
  }
  function cameraHtml(camera, open=false, groups=[], base=null) {
    if(!camera?.available)return '';
    const max=Math.max(1,...(camera.chart||[]).map(row=>row.success_count));
    return `<details class='section camera-panel' data-open='camera' ${open?'open':''}><summary>Lecture des caméras${groups.some(group=>group.code==='CAMERA_CODE_MODE')?` <span class='camera-mode-alert' title='À paramétrer — mode 123 observé : DataMatrix et codes-barres autorisés' aria-label='Paramétrage caméra à vérifier : mode 123 observé'>⚠</span>`:base?.covered&&!base.mode_ok?` <span class='camera-mode-alert' title='À paramétrer — ${esc(base.mode_text)}' aria-label='Paramétrage caméra à vérifier'>⚠</span>`:''}</summary><p class='muted camera-note'>${esc(camera.note)}</p>${cameraBaseHtml(base)}${(camera.chart||[]).map(row=>`<div class='camera-row'><div class='camera-row-heading'><span>${esc(row.label)}</span><strong>${integer(row.success_count)}</strong></div><div class='bar'><i class='${row.status==='zero'?'zero':''}' style='width:${100*row.success_count/max}%'></i></div>${row.base?.mute?'':`<p class='muted'>${esc(row.status_label)}</p>`}${cameraBaseRow(row.base)}</div>`).join('')}<div class='camera-readers'>${['CB1','CB2'].map(reader=>`<section><strong>${reader}</strong><p>${esc(decodingLabel(camera,reader))}</p></section>`).join('')}</div></details>`;
  }
  function diagnosticSummary(group) {
    const headline=diagnosticHeadline(group);
    return `<summary class='diagnostic-summary'><span class='badge ${severity(group)}'>${esc(severityLabel(group))}</span>
      <h3>${esc(group.title)}</h3>${headline?`<span class='diagnostic-metric'>${esc(headline)}</span>`:''}</summary>`;
  }
  function diagnosticContext(group,zone) {
    return `<div class='badges'><span class='badge'>${esc(zone||diagnosticZone(group))}</span>
      <span class='badge'>${esc(group.code)}</span></div>`;
  }
  function robotGroupHtml(group,state) {
    const metrics=group.metrics||{};
    const days=group.daily||[{label:'Dates indisponibles',count:group.occurrence_count,example_start:0,example_count:Math.min(10,(group.examples||[]).length)}];
    const daily=days.map((day,index)=>{
      if(day.observed===false)return `<p class='robot-zero-day'>${esc(day.label)} <span>Période non couverte</span></p>`;
      if(!day.count&&!day.robot_picked_boxes_count&&!day.rejected_boxes_count)return `<p class='robot-zero-day'>${esc(day.label)} <span>Aucune demande</span></p>`;
      const samples=(group.examples||[]).slice(day.example_start,day.example_start+day.example_count);
      const picks=(group.pick_examples||[]).filter(sample=>sample.date===day.date).slice(0,10);
      const boxCounts=metrics.box_metrics_version?`${integer(day.rejected_boxes_count||0)} boîte(s) évacuée(s) · ${integer(day.robot_picked_boxes_count||0)} prise(s) confirmée(s)`:'Données indisponibles — régénérer le rapport';
      return `<details class='robot-day' data-open='robot-day-${esc(group.id)}-${index}'><summary><strong>${esc(day.label)}</strong><span>${integer(day.count)} demande${day.count>1?'s':''}</span></summary><p class='robot-box-counts'>${esc(boxCounts)}</p><p class='muted'>${day.first_time?`De ${esc(day.first_time)} à ${esc(day.last_time)} · `:''}${integer(samples.length)} exemple(s) de demande présenté(s)</p>${samples.map(sample=>sampleHtml(sample,state.connected,'',state.tolerances)).join('')}${picks.length?`<details><summary>Prises confirmées : ${picks.length} preuve(s)</summary>${picks.map(sample=>sampleHtml(sample,state.connected,'',state.tolerances)).join('')}</details>`:''}</details>`;
    }).join('');
    return `<details class='group ${severity(group)}' data-group='${esc(group.id)}' data-open='${esc(group.id)}' ${state.open.has(group.id)?'open':''}>
      ${diagnosticSummary(group)}
      <div class='group-body'>${diagnosticContext(group,'Robot/vidage')}
        <p class='robot-box-counts'>${esc(group.box_summary||'Données indisponibles — régénérer le rapport')}</p>
        <p class='muted'>${esc(group.trace_period||'Dates indisponibles ; rechargez la trace.')}</p>
        <p>${esc(group.compact_box_summary||'')}</p><p class='muted'>${esc(group.ratio_explanation||'')}</p>${baseLinesHtml(group)}
        ${metrics.requests_start?`<p>Demandes observées du ${esc(metrics.requests_start)} au ${esc(metrics.requests_end)}.</p>`:''}
        <p class='muted'>${integer(group.displayed_example_count ?? group.examples.length)} exemples présentés sur ${integer(group.evidence_total ?? group.examples.length)} preuves, sur toute la période.</p>
        <h3>Répartition par jour</h3><div class='robot-days'>${daily}</div><p>${esc(group.symptom)}</p>
        <div class='columns'><section><h3>Causes possibles</h3>${list(group.probable_causes)}</section><section><h3>Contrôles conseillés</h3>${list(group.checks)}</section></div>
      </div></details>`;
  }
  function groupHtml(group,state) {
    if(group.code==='DemVidageComplet')return robotGroupHtml(group,state);
    if(['diffT4','MOTOR_COMM'].includes(group.code))return compactGroupHtml(group,state);
    const examples=group.examples||[],page=state.pages[group.id],measured=Object.keys(group.measurement_stats||{}).length>0;
    const selected=page==null?(measured?examples.slice(0,3):examples):examples.slice(page*25,page*25+25);
    const pagination=measured&&examples.length>3?`<div class="pagination">${page==null?`<button data-page-group="${esc(group.id)}" data-page="0">Voir les ${examples.length} exemples</button>`:`<button data-page-group="${esc(group.id)}" data-page="${Math.max(0,page-1)}" ${page===0?'disabled':''}>Précédents</button><span>Page ${page+1} / ${Math.ceil(examples.length/25)}</span><button data-page-group="${esc(group.id)}" data-page="${page+1}" ${(page+1)*25>=examples.length?'disabled':''}>Suivants</button>`}</div>`:'';
    const explanation=group.field_explanation||group.field_impact||group.impact;
    const metric=group.affected_label||group.metric;
    return `<details class='group ${severity(group)}' data-group='${esc(group.id)}' data-open='${esc(group.id)}' ${state.open.has(group.id)?'open':''}>
      ${diagnosticSummary(group)}
      <div class='group-body'>${diagnosticContext(group)}
        <section><h3>Constat et chiffres</h3>
          ${explanation?`<p class='plain-explanation'>${esc(explanation)}</p>`:''}${group.symptom&&group.symptom!==explanation?`<p>${esc(group.symptom)}</p>`:''}
          ${metric?`<p>${esc(metric)}</p>`:''}
          <p><strong>Premier contrôle</strong><br>${esc(action(group))}</p><p class='muted'>${esc(group.evidence)}</p>
          ${list(group.business_lines)}${baseLinesHtml(group)}<p class='muted'>${group.incident_count} diagnostics · Confiance · ${esc(group.confidence)}</p>
          ${measured?'<p class="muted">Les compteurs, plages et pistes de mesure figurent dans le bilan en haut du rapport.</p>':''}
          ${groupRecurrenceHtml(group)}</section>
        <div class='columns'><section><h3>Causes possibles</h3>${list(group.probable_causes)}</section><section><h3>Contrôles conseillés</h3>${list(group.checks)}</section></div>
        <section class='evidence'><h3>Dernières occurrences <span class='muted'>${integer(group.displayed_example_count ?? examples.length)} exemples présentés sur ${integer(group.evidence_total ?? examples.length)} preuves</span></h3>
          ${group.series?seriesHtml(group,state):selected.map(sample=>sampleHtml(sample,state.connected,'',state.tolerances)).join('')||'<p class="muted">Aucun exemple individuel disponible.</p>'}${group.series?'':pagination}</section>
        <details><summary>Détail des diagnostics illustrés</summary>${(group.incidents||[]).map(item=>`<article class='sample'>
          <strong>${esc(item.start_time_str)} → ${esc(item.end_time_str)} · L.${item.first_line} à L.${item.last_line}</strong>
          <p>${esc(item.title)} · ${item.count} occurrence(s) · ${esc(item.duration)}</p><p>${esc(item.summary)}</p><p>${esc(item.symptom)}</p>
          <p class='muted'>Confiance · ${esc(item.confidence)}</p>${list(item.probable_causes)}${list(item.checks)}</article>`).join('')}</details>
      </div></details>`;
  }
  function compactGroupHtml(group,state) {
    const level=severity(group);
    return `<details class='group ${level}' data-group='${esc(group.id)}' data-open='${esc(group.id)}' ${state.open.has(group.id)?'open':''}>
      ${diagnosticSummary(group)}
      <div class='group-body'>${diagnosticContext(group)}
        <p class='muted'>Observations du ${esc(group.start_time_str)} au ${esc(group.end_time_str)}</p>
        <p>${esc(group.metric)}</p>
        <p>${esc(group.symptom)}</p>${baseLinesHtml(group)}${group.code==='MOTOR_COMM'?`<p class='muted'>${esc(group.field_explanation)}</p>`:''}
        <p><strong>Premier contrôle</strong><br>${esc(action(group))}</p>${group.code==='diffT4'?`<p class='muted'>${esc(group.checks?.[1])}</p>`:''}
        <details><summary>Causes et contrôles complémentaires</summary>${list(group.probable_causes)}${list((group.checks||[]).slice(1))}</details>
        <section class='evidence'><h3>${group.code==='diffT4'?'Observations par fichier':'Épisodes avec défaut de communication'}</h3>
          <p class='muted'>${integer(group.displayed_example_count ?? group.examples.length)} exemples présentés sur ${integer(group.evidence_total ?? group.examples.length)} preuves.</p>${seriesHtml(group,state)}</section>
      </div></details>`;
  }
  function identityText(identity) {
    if(!identity?.pharmacy || !identity.alpha_database)return '';
    return `Pharmacie ${identity.pharmacy} · ${identity.alpha_number?`Alpha ${identity.alpha_number}`:identity.alpha_database}`;
  }
  function identityHtml(identity) {
    if(!identityText(identity))return '';
    return `<div class='hero-identity'><span class='pharmacy-name'><svg aria-hidden='true' width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7'><path d='M9 3h6v6h6v6h-6v6H9v-6H3V9h6z'/></svg>${esc(`Pharmacie ${identity.pharmacy}`)}</span><span class='alpha-identity'>${esc(identity.alpha_number?`Alpha ${identity.alpha_number}`:identity.alpha_database)}</span></div>`;
  }
  /* Le PDF utilise les chiffres complets mais seulement les reperes terrain. */
  function pdfLines(data) {
    const result=[],handled=new Set(),groups=data.groups||[],axes=['length','width','height'];
    const add=(text,kind='text',extra={})=>result.push({text:String(text??''),kind,...extra});
    const table=(headers,rows,widths)=>result.push({kind:'table',headers,rows,widths});
    const page=(title,subtitle)=>add(title,'page',{subtitle});
    const metric=group=>{
      const m=group.metrics||{};
      if(group.code==='DemVidageComplet')return [group.summary,group.compact_box_summary||group.box_summary].filter(Boolean).join(' · ');
      if(group.code==='T5_STALE_UNMEASURED_BOX')return group.priority_impact?.available?group.priority_impact.cycles+' cycles de boîtes bloquants · '+group.priority_impact.episodes+' épisodes observés':'Impact indisponible — régénérer le rapport';
      if(group.code==='C5_SIGNAL_ANOMALY'&&m.c5_metrics_version)return group.metric;
      if(group.code==='DP_MISSING'&&m.observation_metrics_version)return m.confirmed_count+' boîtes sans DP · '+m.recovered_count+' récupérées en relecture'+(m.unattributed_signal_count?' · '+m.unattributed_signal_count+' signalements non attribuables':'');
      if(group.code==='CAMERA_CODE_MODE'&&(m.readers||m.episodes))return [...new Set((m.readers || m.episodes.map(row=>row.reader)))].sort().join(' et ')+' en mode 123 : DataMatrix et codes-barres autorisés';
      return group.affected_label||group.metric||'';
    };
    const card=group=>{
      handled.add(group.id);
      add(group.title,'card',{level:severity(group),label:severityLabel(group),
        metric:group.code==='DemVidageComplet'?[group.summary,group.compact_box_summary].filter(Boolean).join(' · '):metric(group),
        body:group.symptom||group.impact||'',action:action(group)});
    };
    page('Synthèse terrain','Les points essentiels pour préparer le contrôle de l’Alpha');
    add(identityText(data.source?.identity)||data.source?.name||'Trace analysée','identity');
    add(sourcePeriodText(data.source),'note');
    add((data.source?.files?.length||1)+' fichier(s) analysé(s) · '+(data.source?.duration||'Durée indisponible'),'note');
    if(data.source?.gaps?.length)add(data.source.gaps.length+' période(s) non couverte(s) : une absence de trace ne prouve pas un fonctionnement normal.','note');
    add('','kpis',{radar:data.health_radar?.version===2?reportRadar(data):null,values:[
      [integer(data.counts?.analyzed_boxes),'boîtes observées','neutral'],
      [integer(data.counts?.error),'types de problèmes critiques','error'],
      [integer(data.counts?.warning),'types de problèmes en alerte','warning'],
      [data.unknown?.total?number(100*data.unknown.count/data.unknown.total)+' %':'Indisponible','UNKNOWN CB1+CB2 finaux · '+integer(data.unknown?.count)+' / '+integer(data.unknown?.total)+' passages','neutral']
    ]});
    const outcomes=data.robot_outcomes;
    const qualified=data.alpha_qualified_picks;
    const alphaPickSummary=outcomes?null:qualified?.pick_summary;
    const good=goodBoxValues(outcomes?(data.confirmed_storage||unavailableStorage):alphaPickSummary?
      alphaPickMetric(alphaPickSummary,'confirmed'):qualified||data.alpha_storage_estimate||data.good_boxes);
    if(outcomes){
      if(outcomes.covered)add(`Prise par Oméga · ${integer(outcomes.picks)} prises enregistrées côté Alpha. ${omegaCoverage(outcomes)}`,'note');
      const rejected=omegaRejectMetric(data);
      if(rejected)add(`Rejet · ${integer(rejected.count)} sur ${integer(rejected.total)} passages (${goodBoxValues(rejected).status}).`,'note');
    }else if(qualified){
      add(`${alphaPickSummary?'Prises':'Prises qualifiées'} · ${good.ratio?`${good.ratio} passages (${good.status})` : good.status}.`,'note');
      if(alphaPickSummary){
        const without=goodBoxValues(alphaPickMetric(alphaPickSummary,'without'));
        add(`${alphaBeforePickTitle} · ${without.ratio?`${without.ratio} passages (${without.status})`:without.status}.`,'note');
      }
      const coverage=alphaEstimateCoverage(qualified);
      if(coverage)add(coverage,'note');
    }else if(data.alpha_storage_estimate){
      const coverage=alphaEstimateCoverage(data.alpha_storage_estimate);
      add(`Rangement estimé · ${good.ratio?good.ratio+' passages ('+good.status+'). '+alphaEstimateMethod:good.status+'.'}${coverage?' '+coverage:''}`,'note');
    }else{
      const oldMethod=good.ratio&&data.good_boxes.version<3?' · ancienne méthode':'';
      add(`${goodBoxLabel} · ${good.ratio?`${good.ratio} passages (${good.status})${oldMethod}`:good.status}`,'note');
    }
    add('À vérifier en premier','section');
    const priorities=(data.priority||[]).slice(0,3);
    for(const group of priorities)card(group);
    if(!priorities.length)add('Aucun problème prioritaire détecté.','note');
    if(data.alpha_database){
      for(const [day,rises] of baseRises(data.alpha_database))add(`En hausse le ${baseDay(day)} · ${rises.map(rise=>`${rise.title}, ${riseText(rise)}`).join(' ; ')}.`,'note');
      add(baseState(data.alpha_database),'note');
    }

    page('Mesures et présentation','Comparaison avec le produit identifié en base, sans les orientations indécidables');
    add(globalMeasurementText(data.measurements||{}),'note');
    add(measurementTotal(data.measurements||{},data.unknown?.total),'note');
    add(thresholdText(data.measurements),'note');
    table(['Dimension','Hors tolérance / comparables','En moins / en trop'],axes.filter(name=>data.measurements?.axes?.[name]).map(name=>{
      const axis=data.measurements.axes[name];
      return [axisInfo[name].label,integer(axis.anomalies.count)+' / '+integer(axis.all.count)+' · '+(axis.all.count?number(axis.all.outside_percent)+' %':'indisponible'),integer(axis.anomalies.under_count)+' / '+integer(axis.anomalies.over_count)];
    }),[105,230,180]);
    add('Produits à contrôler en priorité','section');
    const products=[];
    for(const name of axes){
      const rows=['under','over'].flatMap(side=>primaryRows(data,name,side).map(row=>({...row,side})));
      rows.sort((a,b)=>b.count-a.count||Math.abs(b.worst)-Math.abs(a.worst)||String(a.barcode).localeCompare(String(b.barcode)));
      for(const row of rows.slice(0,2))products.push([axisInfo[name].label+' '+(row.side==='under'?'−':'+'),(row.name||'Produit identifié')+' · '+row.barcode,row.count+'/'+row.total+' · '+signed(row.worst)+' mm']);
    }
    if(products.length)table(['Axe / sens','Produit / CIP','Boîtes · pire écart'],products,[90,305,120]);
    else add('Aucun produit avec au moins 10 % de défauts par côté. Les cas rares restent inclus dans les totaux.','note');
    add('Deux produits maximum par dimension, classés par effectif puis écart ; les cas rares restent inclus dans les totaux. Listes complètes dans le web.','note');
    const categories=data.orientation_categories?.length?[...data.orientation_categories,{id:'uncertain',label:'Orientations indécidables'}]:[{id:'probable',label:'Orientations probables'},{id:'uncertain',label:'Orientations indécidables'}];
    const orientations=categories.map(category=>{
      const rows=data.orientation_references?.[category.id]||[],first=rows[0];
      return [category.label,rows.reduce((sum,row)=>sum+row.count,0),first?first.barcode+' · '+first.count+'/'+first.total:''];
    }).filter(([,count])=>count);
    if(orientations.length){
      add('Présentation des boîtes','section');
      table(['Constat','Cycles','Produit principal / exploitables'],orientations.map(([label,count,product])=>[label,String(count),product]),[230,65,220]);
      add('Sens physique à vérifier. Catégories non additives ; ces cycles sont exclus du bilan de réglage.','note');
      if((data.orientation_references?.on_edge||[]).length)add('Sur tranche : vérifier la présentation bien à plat et la hauteur de restitution du robot.','note');
    }
    const excluded=Object.entries(data.measurements?.excluded||{}).filter(([,count])=>count);
    if(excluded.length)add('Non comparées : '+excluded.map(([key,count])=>count+' '+(exclusionLabels[key]||key)).join(' · '),'note');
    if(data.technical_exclusion_families){
      add('Référence technique ou absente sur T5','section');
      table(['Famille','Boîtes'],Object.entries(data.technical_exclusion_families).map(
        ([label,family])=>[label,integer(family.count)]),[395,120]);
    }
    const examples=[];
    for(const name of axes){
      const row=['under','over'].flatMap(side=>primaryRows(data,name,side)).sort((a,b)=>b.count-a.count||Math.abs(b.worst)-Math.abs(a.worst))[0];
      const sample=(data.measurement_examples||[]).find(sample=>sample.id===row?.navigation_sample_id||sample.id===row?.sample_ids?.[0]);
      if(sample&&!examples.some(item=>item.id===sample.id))examples.push({...sample,axis:name});
    }
    if(examples.length){
      const rows=[];
      for(const sample of examples.slice(0,3)){
        const index={length:2,width:0,height:1}[sample.axis];
        rows.push(axisInfo[sample.axis].label+' · '+sample.barcode+' · '+sample.measured[index]+' mm mesurés / '+sample.expected[index]+' mm attendus · écart '+signed(sample.deltas[index])+' mm.');
      }
      result.push({kind:'examples',rows});
    }
    groups.filter(group=>({T4_LENGTH:['length'],T5_WIDTH:['width'],T5_HEIGHT:['height'],GLOBAL:axes}[group.code]||[]).some(name=>data.measurements?.axes?.[name]?.all?.count)||group.code==='ORIENTATION'&&orientations.length).forEach(group=>handled.add(group.id));

    page('Lecture et exploitation','Identification des produits, sorties robot et communication des tapis');
    if(outcomes?.covered){
      add('Prise par Oméga','section');
      table(['Destination','Prises'],omegaDestinations(outcomes).map(([key,count])=>[omegaLabels[key],integer(count)]),[395,120]);
      for(const key of ['stored','omega_return']){
        const breakdown=omegaGroups(outcomes,key);
        if(breakdown.length)table([omegaLabels[key],'Prises'],breakdown.map(([kind,family])=>
          [omegaBreakdownLabels[kind]||kind,integer(family.count)]),[395,120]);
      }
      if(outcomes.repasses){
        const {stored_chains,unknown_returns,probable_returns=0,probable_stored_chains=0}=outcomes.repasses;
        add(`Parcours rangés après retour · ${integer(stored_chains)}${probable_stored_chains?`, et ${integer(probable_stored_chains)} probables`:''}. `+
          `${probable_returns?`Dépôts dont la suite est probable, d’après les mesures · ${integer(probable_returns)}. `:''}Dépôts dont la suite reste inconnue · ${integer(unknown_returns)}.`,'note');
      }
      if(outcomes.counts.unknown)add(`Destination à vérifier · ${integer(outcomes.counts.unknown)}.`,'note');
      const followups=omegaGroups(outcomes,'unknown');
      if(followups.length)table(['Action suivante','Prises'],followups.map(([kind,family])=>
        [omegaFollowupLabels[kind]||kind,integer(family.count)]),[395,120]);
      if(outcomes.counts.unmatched)add(`Suivi Oméga indisponible · ${integer(outcomes.counts.unmatched)}.`,'note');
    }else if(outcomes){
      add('Suivi Oméga','section');
      add(omegaNoMatches,'note');
    }
    const alphaBreakdown=outcomes?null:alphaPassageBreakdown(qualified,data.before_robot_pick);
    if(!outcomes&&qualified){
      add('Fiabilité par passage','section');
      const rows=[];
      if(alphaBreakdown&&alphaBreakdown.confirmed!==null){
        rows.push([alphaConfirmedTitle,`${integer(alphaBreakdown.confirmed)} / ${integer(qualified.total)}`]);
      }
      if(qualified.available){
        rows.push([alphaBreakdown?'· Prises qualifiées':'Prises qualifiées',integer(qualified.count)],
          ...alphaConfirmedTypes(qualified).map(([label,count])=>[alphaBreakdown?`dont ${label.toLowerCase()}`:`· ${label}`,integer(count)]));
        if(!alphaBreakdown)rows.push(['Passages hors compteur',integer(qualified.total-qualified.count)]);
      }
      if(alphaBreakdown){
        const {withdrawn,without,uncovered}=alphaBreakdown;
        if(withdrawn.count)rows.push([`· ${alphaWithdrawnTitle}`,integer(withdrawn.count)]);
        if(without)rows.push([alphaBeforePickTitle,integer(without)]);
        if(uncovered)rows.push([alphaUncoveredTitle,integer(uncovered)]);
      }
      if(rows.length)table(['Bilan Alpha','Passages'],rows,[395,120]);
      if(alphaBreakdown?.unknown)add(alphaBreakdown.unknown,'note');
    }
    if(data.before_robot_pick&&(!alphaBreakdown||alphaBreakdown.without)){
      const before=data.before_robot_pick;
      if(!alphaBreakdown)add(beforePickTitle+(before.available?` · ${integer(before.count)}`:''),'section');
      if(before.available){
        const {groups,subtotal,uncertain}=beforePickBreakdown(before);
        const rows=[];
        if(subtotal)rows.push([`${beforePickRefusalTitle} (sous-total)`,integer(subtotal)],
          ...groups.map(([reason,count])=>[`· ${beforePickGroups[reason][0]}`,integer(count)]));
        if(uncertain)rows.push([beforePickGroups.uncertain[0],integer(uncertain)]);
        if(rows.length)table([alphaBreakdown?`Détail · ${alphaBeforePickTitle}`:'Catégorie','Passages'],rows,[395,120]);
        else add('Aucun passage relevé dans ce volet.','note');
        const uncertainDetails=Object.entries(before.details?.uncertain||{});
        if(uncertainDetails.length)table(['Suite à vérifier','Passages'],uncertainDetails.map(([reason,group])=>{
          const [label,explanation]=(beforePickDetails[reason]||alphaDetailLabels[reason]||[reason,'']);
          return [label+(reason==='unlinked_unattributed'?'\n'+explanation:''),integer(group.count)];
        }),[440,75]);
        const ready=before.details.drain?.ready_at_drain?.count;
        if(ready)add(`Prêtes sur T5 lors du vidage · ${integer(ready)}.`,'note');
      }else add('Détail indisponible dans les sources analysées.','note');
      if(before.unavailable_sources?.length)add(`Sources Alpha indisponibles · ${before.unavailable_sources.join(', ')}.`,'note');
    }
    const cameraScenarios=qualified?.camera_scenarios??data.before_robot_pick?.camera_scenarios;
    if(cameraScenarios&&Object.keys(cameraScenarios).length){
      add(`${alphaBeforePickTitle} · ${alphaDetailLabels.camera_unknown_cb1[0]}`,'section');
      add(cameraScenariosNote,'note');
      for(const [key,group] of Object.entries(cameraScenarios)){
        const [title,description]=alphaDetailLabels[key]||[key,''];
        add(`${title} · ${integer(group.count)} tentative(s)`,'section');
        add(description,'note');
        table(['Date / heure','Référence de la tentative','Preuves sources (exemples récents)'],
          (group.occurrences||[]).slice(0,10).map(sample=>[
            sample.time_str||'Non datée',sample.reference||'Non identifiée',
            [sample,...(sample.proofs||[])].map(proof=>`${proof.label||title} · ${proof.file||''} L.${proof.source_line??proof.line}${proof.time_str?' · '+proof.time_str:''}`).join('\n')]),[95,140,280]);
      }
    }
    if(data.camera?.available){
      add('Lecture des caméras'+(groups.some(group=>group.code==='CAMERA_CODE_MODE')?' — À paramétrer':''),'section');
      table(['Caméra / lecteur','Lectures contributives'],(data.camera.chart||[]).map(row=>[row.label+(row.base?.mute?'\n'+row.base.mute:''),integer(row.success_count)+(row.base?' · base '+integer(row.base.count):'')]),[365,150]);
      table(['Groupement','Boîtes décodées / total décodé · part'],['CB1','CB2'].map(reader=>[reader,decodingLabel(data.camera,reader)]),[115,400]);
      if(data.alpha_database?.covered)add(`Base de l’Alpha · ${baseReadParts(data.alpha_database).map(([count,text])=>`${integer(count)} ${text}`).join(', ')}. ${data.alpha_database.mode_text||''}`,'note');
      add('Une boîte peut contribuer à plusieurs caméras : ne pas additionner ces lectures comme des boîtes distinctes.','note');
    }
    const operational=['UNKNOWN','CAM-NO-READ','DP_MISSING','CAMERA_CODE_MODE','DemVidageComplet','MOTOR_COMM','TURNTABLE_COMMAND','REFERENCE_ABSENT','REFERENCE_NON_ALPHATISABLE'];
    const operations=groups.filter(group=>operational.includes(group.code));
    if(operations.length)table(['Niveau','Constat','Premier contrôle'],operations.map(group=>{
      const shown=handled.has(group.id);handled.add(group.id);
      return [severityLabel(group),group.title+(shown?'':'\n'+metric(group))+basePdfText(group),shown?'Voir la priorité en première page.':action(group)];
    }),[65,270,180]);
    add('Prises robot confirmées : hors vidages. Part évacuée = évacuées / (prises confirmées + évacuées).','note');

    const others=groups.filter(group=>!handled.has(group.id)&&severity(group)!=='info');
    if(others.length){
      page('Autres problèmes et actions','Un constat par type de problème ; preuves et sources dans le rapport web');
      table(['Niveau','Constat et effectif','Premier contrôle'],others.map(group=>[severityLabel(group),group.title+'\n'+metric(group)+'\n'+(group.symptom||group.impact||'')+basePdfText(group),action(group)]),[65,270,180]);
    }
    const infos=groups.filter(group=>severity(group)==='info'&&!handled.has(group.id));
    if(infos.length)add(infos.length+' type(s) d’information complémentaire(s) dans le rapport web.','note');
    add('Fichiers, dates et preuves : consulter le rapport web. Les causes et réglages proposés restent à confirmer sur la machine.','note');
    return result;
  }

  /* Mise en page vectorielle locale : cartes indivisibles et tableaux pagines. */
  function buildPdf(data) {
    const encode=value=>String(value??'').replace(/→/g,'>').replace(/[−–—]/g,'-').replace(/’/g,"'").replace(/œ/g,'oe').replace(/\u202f|\u00a0/g,' ').replace(/[^\x20-\x7e\xa0-\xff\n]/g,' ');
    const escape=value=>encode(value).replace(/\\/g,'\\\\').replace(/\(/g,'\\(').replace(/\)/g,'\\)');
    const palette={ink:[.10,.17,.26],muted:[.34,.41,.48],blue:[.10,.31,.49],line:[.84,.89,.93],error:[.72,.14,.21],warning:[.63,.38,.04],neutral:[.10,.31,.49]};
    const pale={error:[1,.95,.95],warning:[1,.97,.90],neutral:[.94,.97,1]};
    const rgb=(color,stroke=false)=>color.join(' ')+(stroke?' RG\n':' rg\n');
    const canvas=typeof document!=='undefined'?document.createElement('canvas').getContext('2d'):null;
    const width=(value,size,bold=false)=>{
      if(canvas){canvas.font=(bold?'bold ':'')+size+'px Arial';return canvas.measureText(encode(value)).width;}
      return encode(value).length*size*.53;
    };
    const wrap=(value,max,size=10,bold=false)=>{
      const lines=[];
      for(const paragraph of encode(value).split('\n')){
        let line='';
        for(let word of paragraph.split(/\s+/).filter(Boolean)){
          while(width(word,size,bold)>max){
            if(line){lines.push(line);line='';}
            let count=1;while(count<word.length&&width(word.slice(0,count+1),size,bold)<=max)count++;
            lines.push(word.slice(0,count));word=word.slice(count);
          }
          if(width((line+' '+word).trim(),size,bold)>max){lines.push(line);line=word;}
          else line=(line+' '+word).trim();
        }
        if(line)lines.push(line);
      }
      return lines.length?lines:[''];
    };
    const pages=[];let body='',y=746,currentTitle='',currentSubtitle='';
    const text=(value,x,top,size=10,bold=false,color=palette.ink)=>{
      body+=rgb(color)+'BT /'+(bold?'F2':'F1')+' '+size+' Tf '+x+' '+(top-size)+' Td ('+escape(value)+') Tj ET\n';
    };
    const rect=(x,top,w,h,color)=>{body+=rgb(color)+x+' '+(top-h)+' '+w+' '+h+' re f\n';};
    const rule=top=>{body+=rgb(palette.line,true)+'38 '+top+' m 557 '+top+' l S\n';};
    const paragraph=(value,x,top,max,size=10,bold=false,color=palette.ink)=>{
      const lines=wrap(value,max,size,bold);lines.forEach((line,index)=>text(line,x,top-index*(size+4),size,bold,color));
      return lines.length*(size+4);
    };
    const end=()=>{if(body)pages.push(body);body='';};
    const begin=(title,subtitle,continuation=false)=>{
      end();currentTitle=title;currentSubtitle=subtitle;
      rect(0,842,595,8,palette.blue);text('TRACEALPHAVIEWER',38,816,9,true,palette.blue);
      const pharmacy=identityText(data.source?.identity);
      if(pharmacy)wrap(pharmacy,257,8).slice(0,2).forEach((line,index)=>text(line,300,816-index*12,8,false,palette.muted));
      text(title+(continuation?' · suite':''),38,786,22,true);
      const h=subtitle?paragraph(subtitle,38,753,519,10,false,palette.muted):0;
      y=753-h-14;rule(y+3);
    };
    const ensure=height=>{if(y-height<56)begin(currentTitle,currentSubtitle,true);};
    const note=(value,kind='note')=>{
      const size=kind==='identity'?17:kind==='example'?9:10,bold=kind==='identity';
      const lines=wrap(value,kind==='example'?495:519,size,bold),h=lines.length*(size+4)+6;
      ensure(h);if(kind==='example')rect(38,y+3,519,h,pale.neutral);
      paragraph(value,kind==='example'?50:38,y,kind==='example'?495:519,size,bold,kind==='identity'?palette.ink:palette.muted);y-=h;
    };
    const drawHealth=radar=>{
      const {unit,points,complete}=healthGeometry(radar.axes,0,0,1),cx=148,cy=y-84,radius=40;
      const color=axis=>(axis.color||healthColors.unavailable).slice(1).match(/../g).map(part=>parseInt(part,16)/255);
      const position=p=>({x:cx+p.x*radius,y:cy-p.y*radius});
      const path=(items,close=false)=>items.map((p,index)=>p.x.toFixed(2)+' '+p.y.toFixed(2)+(index?' l':' m')).join(' ')+(close?' h':'');
      text(radar.title,38,y,11,true,palette.blue);
      body+='0.6 w\n'+rgb(palette.line,true);
      for(const level of [1/3,2/3,1])body+=path(unit.map(p=>position({x:p.x*level,y:p.y*level})),true)+' S\n';
      unit.forEach((p,index)=>{body+=(points[index]?'[]':'[2 3]')+' 0 d\n'+rgb(points[index]?palette.line:color({}),true)+path([{x:cx,y:cy},position(p)])+' S\n';});
      body+='[] 0 d\n1.3 w\n'+rgb(palette.blue,true);
      if(complete)body+=path(points.map(position),true)+' S\n';
      else points.forEach((p,index)=>{const next=points[(index+1)%points.length];if(p&&next)body+=path([position(p),position(next)])+' S\n';});
      radar.axes.forEach((axis,index)=>{
        const p=points[index],u=unit[index],labelX=cx+u.x*64,labelY=cy-u.y*64;
        if(p){const point=position(p);rect(point.x-2,point.y+2,4,4,color(axis));}
        const words=axis.id==='motors'?['Communication','moteurs']:[...(axis.display_lines||[axis.label])];
        if(!axis.hide_rate)words.push(healthMetric(axis)+(axis.coverage==='partial'?' *':''));
        else if(axis.coverage==='partial')words[words.length-1]+=' *';
        words.forEach((word,line)=>{const w=width(word,6.5,line===0);const x=u.x>.3?labelX+4:u.x<-.3?labelX-w-4:labelX-w/2;text(word,x,labelY-line*8,6.5,line===0,color(axis));});
      });
      text('Impact faible vers fort : extérieur vers centre. Gravité des cartes indépendante.',38,y-169,6.5,false,palette.muted);
      text('Fréquences : heures couvertes, interruptions exclues. * Population partielle : détail dans le web.',38,y-179,6,false,palette.muted);
    };
    for(const item of pdfLines(data)){
      if(item.kind==='page'){begin(item.text,item.subtitle);continue;}
      if(item.kind==='examples'){
        // Les reperes facultatifs ne creent jamais une page presque vide.
        const heights=item.rows.map(value=>wrap(value,495,9).length*13+6);
        if(y-23-heights[0]<56)continue;
        text('Repères représentatifs',38,y,13,true,palette.blue);y-=23;
        for(let index=0;index<item.rows.length;index++){
          if(y-heights[index]<56)break;
          note(item.rows[index],'example');
        }
        continue;
      }
      if(item.kind==='kpis'){
        if(item.radar){
          ensure(190);drawHealth(item.radar);
          item.values.forEach(([value,label,tone],index)=>{
            const x=300+(index%2)*130,top=y-18-Math.floor(index/2)*66;
            rect(x,top,124,59,pale[tone]);text(value,x+8,top-6,17,true,palette[tone]);
            paragraph(label,x+8,top-31,108,7,false,palette.muted);
          });y-=187;continue;
        }
        ensure(114);
        item.values.forEach(([value,label,tone],index)=>{
          const x=38+(index%2)*265,top=y-Math.floor(index/2)*58;
          rect(x,top,254,50,pale[tone]);text(value,x+12,top-6,20,true,palette[tone]);text(label,x+12,top-31,9,false,palette.muted);
        });y-=124;continue;
      }
      if(item.kind==='section'){ensure(65);text(item.text,38,y,13,true,palette.blue);y-=23;continue;}
      if(item.kind==='card'){
        const titleLines=wrap(item.text,485,12,true),metricLines=wrap(item.metric,485,11,true),bodyLines=wrap(item.body,485,10),actionLines=wrap('Premier contrôle : '+item.action,485,10);
        const height=29+titleLines.length*16+metricLines.length*15+bodyLines.length*14+actionLines.length*14+22;
        ensure(height);rect(38,y,519,height,pale[item.level]||pale.neutral);rect(38,y,3,height,palette[item.level]||palette.blue);
        let top=y-10;text(item.label.toUpperCase(),52,top,8,true,palette[item.level]||palette.blue);top-=17;
        top-=paragraph(item.text,52,top,485,12,true)+5;
        top-=paragraph(item.metric,52,top,485,11,true)+5;
        top-=paragraph(item.body,52,top,485,10,false,palette.muted)+7;
        paragraph('Premier contrôle : '+item.action,52,top,485,10);y-=height+12;continue;
      }
      if(item.kind==='table'){
        if(!item.rows.length)continue;
        const widths=item.widths||item.headers.map(()=>515/item.headers.length),size=9;
        const rowHeight=row=>Math.max(...row.map((cell,index)=>wrap(cell,widths[index]-18,size).length))*13+12;
        const drawRow=(row,header=false,index=0)=>{
          const height=rowHeight(row);
          if(header)rect(38,y,515,height,[.89,.94,.98]);else if(index%2===0)rect(38,y,515,height,[.97,.98,.99]);
          let x=38;row.forEach((cell,index)=>{paragraph(cell,x+9,y-5,widths[index]-18,size,header,header?palette.blue:palette.ink);x+=widths[index];});
          y-=height;rule(y);
        };
        ensure(rowHeight(item.headers)+rowHeight(item.rows[0]));drawRow(item.headers,true);
        for(let index=0;index<item.rows.length;index++){
          const row=item.rows[index],height=rowHeight(row);
          if(y-height<56){begin(currentTitle,currentSubtitle,true);drawRow(item.headers,true);}
          drawRow(row,false,index);
        }
        y-=14;continue;
      }
      note(item.text,item.kind);
    }
    end();
    const objects=[],add=value=>(objects.push(value),objects.length);
    const f1=add('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>'),f2=add('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>'),ids=[];
    pages.forEach((page,index)=>{
      body=page;rule(43);text('Analyse locale · '+String(data.generated_at||''),38,33,8,false,palette.muted);text((index+1)+' / '+pages.length,514,33,8,false,palette.muted);
      const stream=add('<< /Length '+body.length+' >>\nstream\n'+body+'endstream');
      ids.push(add('<< /Type /Page /Parent PARENT 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 '+f1+' 0 R /F2 '+f2+' 0 R >> >> /Contents '+stream+' 0 R >>'));
    });
    const parent=add('<< /Type /Pages /Kids ['+ids.map(id=>id+' 0 R').join(' ')+'] /Count '+ids.length+' >>'),catalog=add('<< /Type /Catalog /Pages '+parent+' 0 R >>');
    for(const id of ids)objects[id-1]=objects[id-1].replace('PARENT',parent);
    let pdf='%PDF-1.4\n';const offsets=[0];objects.forEach((object,index)=>{offsets.push(pdf.length);pdf+=(index+1)+' 0 obj\n'+object+'\nendobj\n';});
    const offset=pdf.length;pdf+='xref\n0 '+(objects.length+1)+'\n0000000000 65535 f \n';offsets.slice(1).forEach(value=>pdf+=String(value).padStart(10,'0')+' 00000 n \n');
    pdf+='trailer\n<< /Size '+(objects.length+1)+' /Root '+catalog+' 0 R >>\nstartxref\n'+offset+'\n%%EOF';
    return Uint8Array.from(pdf,c=>c.charCodeAt(0));
  }
  function downloadPdf(data) {
    const blob=new Blob([buildPdf(data)],{type:'application/pdf'});const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download='diagnostic-terrain.pdf';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  scope.TraceReport={mount,buildPdf,pdfLines};
})(globalThis);
