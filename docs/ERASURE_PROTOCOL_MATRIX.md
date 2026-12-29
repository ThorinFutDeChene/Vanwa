# Vanwa — matrice des protocoles d'assainissement (P08.7)

Audit établi le **28 décembre 2026**, sur le code exact de reprise DEV10
(`47f7c5889e52732172f2e95a213d5c554529c30f`, arbre
`5b129d6333822ee8914c25fd804229d88587404b`). P08.7 ajoute une voie de
repli CLEAR SATA, testé sur fixtures et restant à qualifier matériellement. Ce document est une matrice de
couverture, **pas une procédure d'exécution** ni une liste d'appareils
autorisés. Il ne contient aucun journal terrain, identifiant matériel réel,
secret, ou numéro de série.

## 1. Référentiel et portée des affirmations

NIST SP 800-88r2 (finale 26/09/2025) remplace la révision 1. Elle décrit
l'assainissement comme la mise hors d'atteinte des données visées compte
tenu du niveau d'effort retenu, et fait dépendre la méthode du risque, du
support, de la politique et de la confiance dans son implémentation.
CLEAR traite le périmètre logique accessible contre les techniques
ordinaires ; PURGE vise une résistance aux techniques de laboratoire en
préservant éventuellement l'usage du support. DESTROY est hors périmètre
logiciel. La validation de l'efficacité ne se confond pas avec le contrôle
du déroulement de la commande. Hors CE (effacement cryptographique), la
révision 2 renvoie aux référentiels techniques applicables (IEEE 2883,
NSA ou norme approuvée par l'organisation). Voir [NIST][N1] et sa
[publication d'annonce][N2].

IEEE 2883-2022 et la pratique recommandée IEEE 2883.1-2025 sont identifiées
auprès de l'éditeur [I1][I1] [I2][I2]. Leur texte intégral sous
achat/abonnement n'a pas été consulté ; aucune clause, table exhaustive de
conformité ou validation externe n'est revendiquée. Le projet de révision
P2883 ne remplace pas automatiquement le texte publié. Les niveaux
« CLEAR possible » ou « PURGE candidat » ci-dessous sont une **classification
conservatrice de conception**, à confirmer par la méthode réelle, le
fabricant, le modèle/firmware, les preuves et la politique applicable ;
ils ne constituent aucune certification NIST/IEEE de Vanwa.

Pour CE, avant d'attribuer PURGE : vérifier que toutes les données ont
toujours été protégées par un chiffrement approprié, périmètre des clés
de données, absence de copies en clair ou de clés récupérables (escrow,
sauvegardes, caches et capacités persistantes), confiance dans la génération
et destruction des clés et confirmation de la fin de l'opération.
Une réinitialisation d'authentification n'est pas nécessairement une
destruction des clés. Les données déjà sorties du support ne sont pas
affectées.

### Légende de maturité (cumulative, strictement séparée du matériel)

- **R** : recherche documentaire ; aucune admission par Vanwa.
- **D** : capacité ou méthode détectée par le code ; la présence effective
  reste à lire sur chaque appareil.
- **I** : parcours moteur effectivement implémenté dans la base.
- **T** : tests logiciels de ce parcours (mocks, fichiers images,
  contrôles de contrat) ; ni preuve de transmission firmware ni résultat
  d'effacement physique.
- **M** : qualification matérielle complète pour un modèle/firmware,
  transport et méthode déterminés. **M non acquis dans cet audit** pour
  toutes les méthodes ; les expériences partielles ne valent pas une
  qualification universelle.
- **C11** : développement P08.7, ne passer à I/T qu'après intégration
  effective et qualification dans le bilan DEV11. Les identifiants
  stables ci-dessous sont ceux de ce catalogue, sans prétendre qu'ils
  existent comme constantes Python.

Toute opération reste conditionnée à une validation de cible unique et
des dépendances, du périmètre, de la capacité exposée, du modèle/firmware,
du niveau demandé, d'un plan explicite et du consentement opérateur.
Une capacité annoncée (D) n'est pas une admissibilité actuelle et le
statut I/T n'autorise pas par lui-même une méthode matérielle.
Une mesure LBA couvre **uniquement** les adresses démontrées ; les
blocs remappés, surprovisionnés, inaccessibles ou non adressables par
l'hôte peuvent conserver des données.

## 2. Contrat réel DEV10, audit de source

| Partie | Modules et comportement effectif DEV10 | Limite et action |
|---|---|---|
| Inventaire | `core.py` / `execution_guard.py` redécouvrent la cible et comparent chemin, majeur:mineur, marque, modèle, série, taille, type, transport ; exclusions selon blocages ; USB protégé. `authorize_probe` n'autorise que certaines interrogations SSD/NVMe. `live_admission.py` / garde de stockage persistant. | Ne pas transformer une permission de probe en permission d'écriture. Conserver protection clé/Live, ensembles liés, montages/holders, identité et exclusivité ; renforcer série dupliquée/topologie selon moteur. |
| Sélection | `policy.py` = sélection de **simulation**. `native_methods.py` expose ordre ATA/NVMe ; `ata_physical.prepare_operation` / `nvme_backend.prepare_operation` choisissent le plan natif sur preuve de précontrôle. | Une priorité fixe n'est pas une preuve de niveau. Pas de repli implicite ; contrat adaptatif P08.7 dans les workers existants. |
| Chemin Live | `ui.py`, clients `live_client.py`, `live_ssd_client.py`, workers `live_hdd.py`, `live_ssd.py`, enregistrement sudoers dans `scripts/build-inside.sh` limité à Python isolé et ces scripts dédiés ; `physical_dispatch.py` contrat commun HDD et SSD/NVMe. | Aucun shell libre/root GUI. Les docstrings historiques « non registered » ne reflètent pas l'enregistrement effectif des deux workers. |
| HDD | `hdd_preflight.py`, `hdd_capacity.py`, `hdd_physical.py`, `hdd_engine.py`. Exclusivité O_EXCL, pas de symlink, descriptor bloc et identité ; lecture HPA/DCO, capacité noyau confirmée ; 1 passage zéros par pwrite, fsync, BLKFLSBUF, relecture pread intégrale et comparaison. Compteurs écrits et relus distincts. Limite 512/4096 octets secteurs. | Seulement HDD ATA/SATA ; pas de multipasse/pseudo-aléatoire réel. Contrôler de nouveau taille/identité à la fin et aux frontières critiques dans P08.7. Tout échec de preuve interdit la réussite ; pas d'extension de taille. HDD seul : contrôle antiveille APM/standby ciblé, pas à appliquer aveuglément au SSD. |
| ATA SSD | `ata.py`, `ssd_capabilities.py`, `ssd_preflight.py`, `ata_physical.py`, `ata_backend.py`, `ata_sanitize.py`, `ata_recovery.py`. IDENTIFY en anglais C, parser Security explicite/contradictions ; descripteur exclusif lecture seule ; commandes bornées via FD ; temporaires de sécurité protégés ; preuve de fin firmware ; timeout 24 h observation des opérations longues. | `ATACapabilities.blockers` global refuse toute famille en cas de freeze Security. `inspect_exclusive`, plan, backend revérifient ces blocages. Ce refus conservateur n'établit pas l'indisponibilité normative des autres familles ; ne pas retirer arbitrairement ce garde. Le précontrôle SSD de DEV10 ne collecte pas HPA/DCO comme HDD ; attention avant une prétention appareil entier ou PURGE. |
| ATA recheck | `ata_recheck.py` / `ata_recheck_view.py` : inventaire unique, identité/topologie recontrôlées, appel de worker en contrôle seulement ; journal séparé et résultat conservé, aucun jeton d'exécution. | Aucun dégel universel. Ne pas confondre état « prêt au contrôle » avec effacement. |
| NVMe | `nvme_caps.py`, `nvme_evidence.py`, `nvme_scope.py`, `nvme_backend.py` : SANICAP/OACS/FNA/NN, inventaires actif et alloué concordants, preuve NSID sysfs, double collecte ; contrôle parent sysfs, NQN, PCIe unique, FD contrôleur + namespace, pas de multipath/fabrics. Format préserve géométrie LBA/PI/métadonnées ; log sanitize binaire et fraîcheur exigée. | Plusieurs namespaces, contrôleurs multiples, fabrics refusés. Pas de nouvelle portée per-namespace sanitize, ni media verification avancée, ni preuve externe du firmware. Réexaminer état Sanitize avant toute autre famille, notamment Format après commande incertaine ; le succès du code retour seul ne constitue jamais une validation universelle. |
| Rapports | `physical_result.py`, `native_report.py`, `operation_report.py`, `report_schema.py` / `recap_schema.py`, export PDF Manager. v4 : tentative physique non certifiée distincte, succès natif avec statut frais ; métriques natifs nulles si non mesurées. | `physical_verified` ne signifie pas automatiquement PURGE. P08.7 doit conserver compatibilité et préciser le niveau réel et les limites CLEAR ; aucun certificat de réussite si partiel/indéterminé. |
| Trace et puissance | `diagnostic_journal.py`, `diagnostic_view.py`, `storage_guard.py`; persistance et conservation si erreur/anomalie/interruption, consultation/export Manager. Live antiveille Xorg/logind, sleep masks, USB autosuspend désactivé ; batterie/secteur signalés. | Protection thermique/critique maintenue. Arrêt/redémarrage volontaire DEV10 au repos seulement. Pas d'arrêt automatique ni suppression du journal avant réussite conditionnée au rapport durable. |

Les tests DEV10 couvrant les modules comprennent `test_ata*`,
`test_p08_2_ata_preflight`, `test_p08_4_ata_recheck`,
`test_hdd_capacity`, `test_hdd_preflight`, `test_hdd_physical`,
`test_hdd_physical_report`, `test_nvme_backend`,
`test_nvme_caps`, `test_nvme_scope`, `test_nvme_evidence`,
`test_nvme_raw_log_p06`, `test_nvme_compatibility_p06`,
`test_nvme_admission_regression`, `test_live_ssd`,
`test_physical_dispatch`, `test_diagnostic_physical`,
`test_ssd_preflight`, `test_ssd_probe_guard`. Ils constituent des
preuves de logiciel, pas de qualification firmware. Un fichier image
n'a pas les comportements d'un contrôleur réel, du cache matériel,
du FTL ou du bus de stockage.

## 3. Matrice méthode par méthode

### Garde-fous communs à toutes les lignes

**Alimentation** : secteur fiable, réserve batterie saine, température
surveillée, pas de veille ou débranchement ; aucune neutralisation
des protections critiques. En fonction du protocole et du firmware, attendre
jusqu'au délai approprié (durée indéterminée si pas de compteur mesurable).
Pour une opération native acceptée ou possiblement acceptée, son arrêt,
la perte du processus, un timeout, une perte d'alimentation ou de connexion
ne doivent jamais conduire à un nouveau traitement automatique. Journal
conservé et état incertain jusqu'à interrogation de statut compatible et
nouveau plan. Pour l'écrasement hôte, toute interruption avant relecture
complète = non certifié. Aucun déblocage, changement de configuration,
réinitialisation de bus, suspension improvisée, hotplug interne ou
démasquage HPA/DCO automatique.

**Transport** : identification du support et du contrôleur réel par
sysfs/WWID/identité ; la présence d'un outil ou de `/dev/sdX` ne prouve
ni accès aux commandes ni périmètre. Une commande LUN/namespace/appareil
ou sous-système n'est admissible que si tous les espaces concernés sont
inventoriés, libres et explicitement autorisés ; refuser les ponts ou
RAID incapables de fournir cette preuve.

**Résultat** : pour l'écrasement, nombre exact d'octets écrits et relus,
synchronisation/cache flush et égalité pleine sur la capacité confirmée.
Pour le natif, distinguer commande envoyée, acceptée, en cours,
terminée, échouée ou inconnue ; vérifier status et identité renouvelés
avec preuve de fraîcheur et vérifier l'étendue et les garanties selon le
fabricant. Montrer les métriques inconnues comme telles. Zéros lus après
deallocation ne prouvent pas l'effacement des cellules. Le rapport doit
expliciter portée, niveau, méthode, limites et version du moteur. Une
opération destructive n'est jamais exécutée pour découvrir sa capacité.

### 3.1 Écrasement et ATA

| ID / méthode | Technologie, transport, périmètre | Capacités, blocages et preuves propres à la méthode | Effets, suivi, interruption, niveau possible | Couverture DEV10 → P08.7 |
|---|---|---|---|---|
| HDD-WRITE-ZERO-VERIFY | HDD ATA/SATA ; tout LBA noyau confirmé HPA/DCO/AMAC selon capacité | Descriptor O_RDWR exclusif, ATA identité, secteur et capacité égaux aux valeurs natives ; refuser limites cachées/inconnues, lecture seule et accès occupé. fsync/BLKFLSBUF et comparaison intégrale. | 1 passage zéro + lecture, progression octets ; durée fonction de capacité et vitesse ; défaut/arrêt = non certifié. **CLEAR** du périmètre, pas des blocs remappés. | D I T ; M à faire. Python/ioctl + hdparm [A1][A1] [A2][A2]. |
| HDD-WRITE-PRNG | HDD ; LBA exposés | Même garde ; motif reproductible/identifié et vérification sur chaque octet sans divulguer contenu de l'utilisateur ; ne pas accepter lecture échantillonnée pour le contrat intégral. | Écriture propre, usure et durée ; preuve finale du motif, pas de gain de niveau garanti par rapport au zéro. CLEAR possible. | R ; pas moteur physique dédié. |
| HDD-WRITE-MULTIPASS | HDD ; LBA exposés | Même garde, politique exigeant des passages précis, chaque passe mesurée + vérification ; choix et durée explicites. | Temps/énergie proportionnels ; interrompu ou passe manquée non certifié ; ne garantit pas PURGE. | R ; `nwipe` est installé, non orchestré. |
| SSD-ATA-WRITE-ZERO-VERIFY | SSD SATA natif ; totalité LBA accessibles confirmés, pas cellules réservées/remappées | État ATA connu non locked/non enabled, pas compteur expiré, native non active/non incertaine, capacité et absence de limitation vérifiées, O_RDWR exclusif, identité/topologie stable. Freeze Security isolé n'autorise pas à lui seul : il ne bloque pas nécessairement l'I/O ordinaire. | Un seul passage + flush + comparaison intégrale. Usure limitée à un passage, pas de multipasse par défaut. CLEAR uniquement ; toute erreur ou divergence = non certifié. | **D I T (P08.7)** ; absence en DEV10, implémenté et testé sur fixtures. M reste ouvert ; Sanitize annoncé ou ambigu exclu. Références [A2][A2] [N1][N1] ; qualification de code et matériel séparées. |
| ATA-SEC-ERASE | SSD SATA/ATA natif en DEV10 (HDD protocole possible mais non routé) ; espace user LBA, attention max réduit | Security support annoncé et états supported/not enabled/not locked/not frozen/not expired connus ; plan exact, mot de passe temporaire persisté AVANT activation, états après activation et fin revérifiés. | Commande bloquante possiblement longue, activation laisse risque verrouillage après coupure ; récupération dédiée pas de mot de passe arbitraire. CLEAR possible ; PURGE seulement garanties spécifiques positives, pas par nom. | D I T SSD, M non ; HDD R. hdparm 9.65 [A2][A2] [V1][V1]. |
| ATA-SEC-ENHANCED | SSD SATA/ATA, HDD si documenté ; portée élargie selon firmware | Toutes préconditions Security précédentes, Enhanced annoncé ; preuve du mécanisme constructeur, remappés/hors LBA et clés si CE. | Temps variable ; mêmes risques de verrouillage/interruption. PURGE candidat selon preuves constructeur, jamais automatique. | D I T SSD seulement, M non. [A2][A2] [V1][V1]. |
| ATA-SAN-BLOCK | SSD SATA/ATA ; domaine Sanitize de l'appareil | IDENTIFY Sanitize + BLOCK ERASE EXT, status Sanitize séparé admissible, états Security et éventuelle interaction documentés, pas d'opération active/échouée/gel Sanitize. | Traitement interne, indicateur de progrès du firmware si disponible ; statut terminal frais, pas code retour seul ; peut reprendre après power loss. PURGE candidat selon garanties réelles. | D I T sur SSD ; DEV10 freeze Security bloque conservatoirement ; qualification indépendance et matériel ouverte. [A1][A1] [V2][V2]. |
| ATA-SAN-CRYPTO | SED SATA/ATA ; clés actives du domaine appareil | Sanitize + CRYPTO SCRAMBLE EXT, exigences précédentes, preuve des données et clés couvertes ; pas déduire SED d'AES brochure. | Changement/destruction de clés, fin parfois rapide exige preuve fraîche ; possible travail de fond/reprise. PURGE candidat CE sous conditions §1. | D I T SSD, M non ; preuve crypto/modèle et freeze à compléter. |
| ATA-SAN-OVERWRITE | SATA/ATA HDD/SSD selon annonce (DEV10 SSD seulement) | Sanitize + OVERWRITE EXT, motif et nombre de passages admis, statut initial idle et final frais ; scope appareil. | Plus long, usure SSD, statut pollable ; pas d'interruption arbitraire. PURGE candidat si traitement physique interne documenté. | D I T SSD, M non ; HDD R. |

Les trois variantes ATA SANITIZE partagent `ata_sanitize.py` et
`NativeATA` (statut SD0–SD4, ancien succès rejeté s'il n'est pas frais).
Ne pas conclure de **Security Frozen** que le support est illisible ou
que la famille Sanitize est gelée ; à l'inverse ne jamais supposer
Sanitize admissible. Les verrous sont propres à plusieurs fonctions
ATA (Security, Sanitize, HPA, DCO/AMAC), et l'interaction avec Security
et le mode restricted doit être démontrée pour la version ACS et le
firmware. Le code DEV10 bloque en commun ces opérations ; le chantier
spécifique consiste à distinguer les preuves et conserver le refus
quand une condition n'est pas établie, sans introduire de commande
antifreeze/contournement. L'état du compteur et la présence/absence
d'une méthode ne se déduisent pas d'un message d'erreur d'outil.

**Capacité ATA** : `hdparm -N` sans paramètre lit limite visible/native ;
`--dco-identify` lit le DCO sur les appareils qui l'exposent. Le code
HDD exige trois limites cohérentes et égales à la capacité noyau ;
commande non prise en charge, ambiguë, bloquée par pont ou non attestée
n'est pas une preuve d'absence. Pour les générations ACS modernes
l'Accessible Max Address Configuration et l'absence démontrée d'une
fonction historique sont à traiter explicitement [A1][A1]. Refuser
les scopes incomplets ; ne pas « restaurer » le DCO, augmenter la
capacité, modifier les états de Security ou supposer un HPA inexistant
pour faire passer le test. Même une capacité exposée complète ne prouve
pas l'absence de cellules réservées.

### 3.2 NVMe PCIe local

Tous les moteurs NVMe existants sont **un contrôleur, un namespace actif
et alloué, PCIe local** ; vérifications `nvme_evidence`, `nvme_scope`,
`nvme_backend`. Le suffixe du nom n'est pas une preuve de parentage ;
le sysfs et la topologie réels sont indispensables [NV3][NV3]. Les
commandes Sanitize traditionnelles portent sur le sous-système
NVM ; le support de Sanitize Per Namespace publié dans des normes plus
récentes ne réduit pas le périmètre des commandes existantes.

| ID / méthode | Périmètre et capacité | Blocages, preuves spécifiques et effets | Niveau possible et couverture |
|---|---|---|---|
| NVME-FORMAT-SES1 | User Data Erase, namespace selon FNA (peut affecter tous les espaces) ; OACS Format | NSID inventorié, FNA et scopes sans autre namespace ; garder LBAF/MSET/PI/PIL ; retour natif et géométrie finale identique ; timeout/erreur = incertain. Relecture LBA possible, ne prouve pas zones internes. | CLEAR minimum candidat ; PURGE pas inféré du seul SES1. D I T, M non. nvme-cli [NV1][NV1] [NV3][NV3]. |
| NVME-FORMAT-SES2 | Cryptographic Erase, FNA et scope réel ; OACS Format et FNA crypto supporté | Mêmes gardes, preuve de clés et chiffrement §1 ; commande potentiellement courte, pas de réussite prématurée. Contrôle géométrie et identité. | PURGE candidat CE. D I T, M non. |
| NVME-SAN-BLOCK | NVM subsystem ; SANICAP block erase | Sanitize status initial admissible, action et scope corrélés ; maintien des protections ; log binaire final frais, Global Data Erased attendu. | PURGE candidat ; progress firmware, reprise/échec après reset possibles. D I T, M non. [NV2][NV2] [NV4][NV4]. |
| NVME-SAN-CRYPTO | NVM subsystem ; SANICAP crypto erase | Conditions précédentes + CE §1 (clés couvertes) ; action fraîche, même si rapide. | PURGE candidat CE. D I T, M non. |
| NVME-SAN-OVERWRITE | NVM subsystem ; SANICAP overwrite | Conditions précédentes, pass count/motif explicites (DEV10 un passage zéro) ; durée/usure ; statut de fin frais. | PURGE candidat si garanties constructeur. D I T, M non. |
| NVME-SAN-PER-NS | Namespace, spécification plus récente et capacité effective | Prouver le support et la portée distincte, version pilote/outil, inventaire et isolement ; aucune substitution au Sanitize global. | R ; extension P08.12, CE conditionnel. |
| NVME-HOST-CLEAR | Namespace local LBA exposés | O_RDWR et mêmes protections + capacité, aucun natif actif/incertain ; écriture/flush/relecture complète. | CLEAR seulement ; R, hors repli SATA de DEV11. |

Un log Sanitize déjà réussi n'est pas une preuve de nouvelle opération :
exiger état initial différent ou progression observée et action finale
correspondante ; le code DEV10 garde les métriques d'octets natifs
indéterminées. La fin de Format repose sur retour réussi et géométrie
inchangée ; elle n'est pas l'équivalent d'un contrôle intégral des cellules.
Le passage éventuel à une autre méthode doit recevoir une preuve de
non-activité native, pas simplement la fermeture d'une fenêtre.

### 3.3 SCSI / SAS / SAT

SCSI/SAS : LUN identifié, chemin et ID persistants, contrôleurs/RAID/cache
et mappings réels, REPORT SUPPORTED OPERATION CODES / INQUIRY / READ
CAPACITY / VPD, protection/format de blocs, non monté et exclusif.
Une réponse SCSI ou ATA via SAT n'est recevable que si la traduction
et les erreurs de l'interface sont établies. Aucune commande
directe ne doit effacer un membre RAID ou un volume voisin non autorisé.
SBC-4 INCITS 506-2021, historique officiel T10 et outils de référence
[S1][S1] [S2][S2] [S3][S3] [S4][S4].

| ID / méthode | Portée et preuve spécifique | Effets, suivi, interruption et niveau possible | État |
|---|---|---|---|
| SCSI-SAN-BLOCK | LUN/média ; SANITIZE service action block supported, statut via sense, scope et retour de disponibilité réinterrogés | Traitement interne, masque les données pendant opération, peut continuer après coupure ; preuve terminale indépendante. PURGE candidat. | R, pas de moteur ni sg3-utils requis DEV10. |
| SCSI-SAN-CRYPTO | LUN/média et clés ; service action crypto, CE §1 | Même suivi, preuve de clé/portée, pas de succès par temps court. PURGE candidat CE. | R |
| SCSI-SAN-OVERWRITE | LUN/média ; action overwrite et motif/passes | Idem, plus long ; statut sense frais. PURGE candidat si garantie d'étendue. | R |
| SCSI-FORMAT-UNIT | LUN, FORMAT UNIT et options d'initialisation/PI qualifiées | Peut changer format ou capacité et liste défauts ; une initialisation ou un fast format n'atteste pas l'effacement ; contrôler réellement portée, géométrie et données. CLEAR conditionnel au traitement prouvé. | R |
| SCSI-WRITE-SAME | Plage de LBA du LUN, support, taille max et options ; aucun UNMAP implicite pour une preuve d'écrasement | Contrôler tous les LBA et relire motif ; si UNMAP, aucune mesure d'écriture déduite. CLEAR possible si écriture démontrée, pas PURGE. | R |
| SAS-HOST-CLEAR | HDD/SAS ou LUN direct identifié ; accès exclusif et READ CAPACITY | Un passage + flush/relecture pleine, limites de LUN et remappages ; CLEAR seulement. | R : simulation SAS existante, HDD physique DEV10 ATA/SATA uniquement. |

Les extensions de `sg3-utils` exposent aussi des diagnostics et des
modes de sortie d'échec qui ne sont pas des procédures d'assainissement.
L'état de failure mode ne doit jamais provoquer une relance automatique.

### 3.4 TCG Storage Opal / Enterprise

Mode recherche exclusivement. SSC et version réelle, Level 0 Discovery,
transport security protocol effectif, état Locking SP et TPer,
capacité de Data Removal, autorité appropriée, modèle/firmware
documentés. Vérifier la nature du mécanisme et son étendue ; les
SSC non chiffrants (Pyrite par exemple) ne démontrent pas un CE.

| ID / méthode | Périmètre, garde et preuve | Effets/état après interruption/niveau | État |
|---|---|---|---|
| TCG-OPAL-REVERT | TPer/Admin ou Locking SP selon méthode, état, autorité authentifiée et spec implémentée | Retour à état usine et possible élimination de clés ; l'état Manufactured-Inactive peut n'avoir aucun effet. Suivi d'interruption et critères de retrait de données ; PURGE candidat uniquement avec CE prouvé. | R ; Opal v2.30 [T1][T1] |
| TCG-OPAL-REVERTSP | SP/périmètre réellement couvert ; options conservation clé et Data Removal contrôlées | Peut réinitialiser une partie de sécurité ou conserver des données selon mode ; refuser garantie globale sans preuve, état interrompu indéterminé. | R |
| TCG-PSID-REVERT | Opal/Opalite compatible et autorité PSID confirmée, preuve d'autorisation du propriétaire, secret fourni volontairement depuis étiquette/document constructeur, jamais lu sur interface | Réinitialisation destructive lorsque applicable ; authentification n'est pas preuve de destruction des clés. Vérifier fin réelle et mécanisme, ne pas instrumenter secret dans argv/logs ; PURGE conditionnel CE. | R ; PSID Feature Set 1.00 05/08/2015 [T2][T2] |
| TCG-ENTERPRISE-ERASE | SSC Enterprise distinct, Band/autorités et clés par domaine, périmètre des plages et autres bandes | Effacement cryptographique de domaine prouvé seulement ; pas supposer compatibilité PSID Opal ; état et clés après opération, risque phase de transition. | R ; Enterprise v1.01 [T3][T3] |
| TCG-PYRITE-RESET | SSC Pyrite, état et éventuel mécanisme de data removal documentés | Revert simple n'est pas un effacement cryptographique. Ne classer aucune purge sur un reset. | R [T4][T4] |

Dans Opal 2.30, les effets de Revert dépendent notamment du cycle de vie
du Locking SP. Après interruption, l'indicateur de retrait interrompu
doit être pris en compte ; un retour de méthode ne prouve pas la fin
des opérations de fond. Le document PSID précise que la valeur secrète
de la présence physique n'est pas fournie par l'interface. Rechercher
l'autorité et les fonctions de découverte sans connaître/deviner de
mot de passe. Aucun essai d'authentification destructif par défaut,
aucune copie d'une valeur PSID dans une commande, journal, capture ou
rapport. Outils candidats `sedutil`/constructeur, non intégrés ; le
support effectif de la version et du transport doit être qualifié.

### 3.5 eMMC, UFS, USB, SD et autres supports

JESD84-B51 eMMC 5.1 / JESD220 UFS (révision exacte selon appareil)
sont les familles normatives à acquérir. Site JEDEC inaccessible à
l'outil de recherche (robots), texte intégral non vérifié. Références
primaires accessibles : documentation des pilotes Linux MMC et UFS,
et fabricant Kioxia pour UFS 4.0 [M1][M1] [M2][M2] [M3][M3].
Aucune clause JEDEC non lue n'est supposée. USB Mass Storage/UAS
transportent des commandes ; la méthode d'assainissement n'est pas
uniforme. Pour SD, la spécification publique simplifiée n'est
qu'une partie du corpus et inclut des conditions de licence [SD1][SD1].

| ID / méthode | Détection, portée et refus | Effet, suivi, preuve et niveau possible | État |
|---|---|---|---|
| EMMC-SEC-ERASE | eMMC natif MMC ; EXT_CSD, capacité et groupes d'effacement, user/boot/RPMB/GP, support et statut de protection ; pas périphérique USB qui masque le MMC | Erase sécurisé des plages admissibles si garanti par version/mémoire ; vérifier fin et toutes régions autorisées, état après interruption documenté. PURGE candidat si preuve exacte. | R, mmc-utils et norme à qualifier. |
| EMMC-SEC-TRIM | eMMC natif MMC, capacité Secure Trim, alignements, phases imposées par version | Suivi de séquence intégrale, chaque étape vérifiée ; une seule phase/discard ne vaut pas traitement complet ; coupure = non confirmé. PURGE candidat selon fabricant. | R |
| EMMC-SANITIZE | EXT_CSD support Sanitize, couverture mappée/non mappée et séquence préalable conforme, partitions exclues clairement | Opération de fond et statut ; exige fin attestée, état après interruption et preuve du constructeur. PURGE candidat si méthode/scope démontrés. | R ; [M1][M1] [M4][M4]. |
| UFS-SEC-REMOVAL | UFS pilote natif, version, descriptors, bSecureRemovalType et capacités, LUs réels/boot/RPMB | Traitement dépend de la mémoire, configuration et firmware ; pas d'activation par nom ; preuve du mécanisme, statut et fin. PURGE candidat, pas générique. | R |
| UFS-PURGE | UFS, support et portée exacte de Purge/status, y compris relation entre LUs et espaces non mappés | Poll du statut documenté et traitement de coupure ; pas supposer que RPMB Purge (annoncé sur certains UFS 4.0 Kioxia) efface tout l'appareil. | R, [M2][M2] [M3][M3]. |
| USB-HOST-CLEAR | Clé USB, SSD/HDD bridge ou lecteur externe ; périphérique explicitement non-Vanwa, taille stable, O_RDWR exclusif, preuve topologique et sécurité physique | Écriture+flush+relecture de la capacité accessible, contrôleur USB/FTL/réserves non traités ; CLEAR seulement. | R, **USB protégé DEV10**, ne pas retirer cette protection en P08.7. |
| USB-NATIVE-SAT-SCSI | Périphérique/bridge SATA/SCSI avec support SAT/SG/UAS prouvé, scope du support réel et passage exact des commandes | Suivre méthode sous-jacente ; timeout USB ou reset laisse état incertain ; refus si traduction ou identité incomplète. Aucun USB Secure Erase universel. | R |
| SD-HOST-CLEAR | SD native/lecteur de carte, identité et capacité réelle ; verrou mécanique/logique, type et topologie | Écriture + relecture des LBA, FTL et régions protégées non traités. CLEAR uniquement. | R |
| SD-ERASE-DISCARD | SD native, version, capacités ERASE/DISCARD et plage, état carte, passage effectif | Effacement logique ou discard ; valeurs logiques après effacement varient selon carte. Pas de PURGE par lecture de zéros ou disponibilité de discard. Validation constructeur et norme nécessaires. | R [SD1][SD1] [SD2][SD2]. |
| OEM-SECURE-WIPE | BIOS/UEFI et fonctions propriétaires, modèle/firmware et périmètre documentés ; possibilité d'affecter tous les supports | Procédure externe autorisée, preuve et statut récoltés séparément ; aucune manipulation automatique de firmware ; pas de certificat Vanwa par simple invocation. | R |
| RAID-HYBRID | SSHD, HBA/RAID, stockage virtualisé ou couche chiffrante ; inventorier cache NAND, membres, contrôleur et snapshots, portée réelle | Un écrasement du volume logique n'efface pas nécessairement ses membres/caches/snapshots ; scope et preuve de chaque méthode requis. | R ; refuser si aucun plan admissible. |
| DISCARD-RESET-NOT-SANITIZE | TRIM, UNMAP, deallocate, formatage rapide, suppression de partition ou reset logiciel | Une modification de mapping, d'accès ou d'état d'usine ne démontre ni réécriture ni élimination des anciennes copies. Secure Discard existe sur matériels précis, mais nécessite preuves indépendantes du contrôleur. | Non admis comme preuve de PURGE ; R pour capacités propriétaires. [U1][U1] [V2][V2] |
| DESTROY | Destruction physique | Hors logiciel ; pas d'instruction ni attestation Vanwa. | Hors périmètre |

## 4. Recherche ciblée : famille Samsung SSD 860 PRO (référence publique)

Il s'agit d'une fiche de modèle, pas d'un résultat de mesure d'un disque
client. La [data sheet 860 PRO rev. 1.1][SM1] décrit SATA, AES-256
matériel, TCG Opal v2.0 et Encrypted Drive IEEE1667. Le [guide Magician
7.2.0][SM2] liste explicitement le **860 PRO** parmi les modèles
compatibles PSID Revert ; il avertit des blocages BIOS Security Freeze,
des limitations des interfaces et du retrait de disque sur systèmes ne
supportant pas le hotplug. Le guide est documentaire, pas une
autorisation de manipuler un support en fonctionnement.

Le [portail Samsung firmware][SM3] propose pour la famille 860 PRO
l'image RVM02B6Q ; aucune note publiée consultée ne permet de
démontrer la disponibilité d'une commande Sanitize, d'une méthode CE
ou d'un mode Opal **pour chaque version RVMxxB6Q**. Pas de flash
firmware planifié ou automatique. La [FAQ Samsung SSD interne][SM4]
documente Secure Erase ATA sous Linux sous réserve d'un état non
frozen. Cela n'établit pas une méthode de dégel universelle. Les
suggestions de manipulation d'alimentation dans la documentation
constructeur ne sont pas un protocole qualifié sur tout PC.

Conclusion DEV11 : sur SSD ATA Security frozen, le parcours de
recontrôle DEV8 reste utile ; le contrôle n'est pas un dégel.
Pour rechercher une alternative native :
- relever IDENTIFY et statut Sanitize (lecture seule conditionnée à
  l'annonce de la famille et au support du transport), états Security
  distincts, preuves HPA/DCO/AMAC, capacité et géométrie cohérentes ;
- pour Opal, futur probe Level 0 Discovery/SSC, version, états, portée
  des clés et Data Removal, via interface approuvée et outil audité ;
  le modèle PSID-compatible sur papier ne prouve pas les préconditions
  effectives ni le mécanisme de traitement de données ;
- si aucune méthode native admissible et que le **repli CLEAR**
  est autorisé explicitement, que le support est accessible en
  écriture exclusive et toutes preuves de sécurité satisfaites,
  proposer l'écrasement intégral vérifié du périmètre accessible,
  avec avertissement sur réserves/remappages. Si PURGE est requis,
  refuser plutôt que dégrader silencieusement le niveau.
Une reprise après état native incertain n'est **pas** un simple repli.
La politique antiveille, l'arrêt volontaire au repos et la sécurité
matérielle ne changent pas.

## 5. Constructeurs : références, pas d'intégration automatique

Les documents suivants ont été consultés le 28/12/2026 ; la couverture
déclarée par des fabricants n'est ni une mesure ni une validation Vanwa.
Pour chaque famille l'étape suivante est la validation modèle exact,
version de firmware, interface (directe, VMD, SAT, RAID), preuve de
capacité, scope, blocage/état, résultat, licence et provenance.
Ne pas embarquer les exécutables propriétaires dans le Live sans
droit explicite, preuve de compatibilité et méthode de vérification.

| Fabricant | Documentation primaire/version ; constat de recherche et limite |
|---|---|
| Samsung | [SM1][SM1], [SM2][SM2], [SM3][SM3], [SM4][SM4]. Magician : Secure Erase/PSID pour modèles listés ; voir §4. Aucun binaire propriétaire intégré. |
| Seagate | [Secure Data Deletion Matrix][V1] : distingue variantes ATA, SCSI, NVMe selon support, firmware et communication ; [SeaTools guide][V3] Rev B mars 2022 ; [openSeaChest][V4] MPL 2.0. Étudier commandes normalisées, pas équivalence garantie de tous modèles Seagate. |
| Western Digital | [ISE Overview][WD1], [Data Protection][WD2] : produits HDD/SED/ISE différenciés, mécanismes standards et CE possibles. Aucun profil universel. |
| SanDisk | [SSD Dashboard User Manual][SD3], ancienne génération (Secure Erase/Sanitize et PSID selon appareil) ; [Data Protection][SD4]. Les fonctionnalités documentées peuvent varier avec modèle, version et interface ; pas de redistribution Dashboard. |
| Crucial / Micron | [Storage Executive guide][MC1], sanitize/format/PSID distincts ; [portail Micron][MC2], et [guide Crucial][MC3] : distinguer support et interfaces. Ne pas confondre remise à zéro et CE prouvé. |
| Kingston | [KSM User Guide][K1] et [SSD Manager support][K2] : ATA Secure Erase et fonctions sur modèles Opal, USB non pris en charge par KSM. [Guide spécifique][K3] illustre dépendance au gel, pas une méthode universelle. |
| Intel / Solidigm | [Storage Tool secure erase][SI1], [Opal Revert][SI2], [outil/version OEM][SI3]. Linux SST pour modèles SATA/NVMe supportés, firmwares OEM distincts. Vérifier droits ; pas de binaire SST intégré. |
| Kioxia | [SSD Utility][KI1] (CLUF et Windows), [guide v6.2.0.27][KI2] : Secure Erase et Format NVMe selon modèle ; RAID non garanti. [UFS 4.0][M3] : fonctions différentes selon génération. |
| Toshiba | [Storage Utilities v3.1.1][TO1] : Secure Erase et Block/Crypto Erase conditionnés au Sanitize annoncé ; anciennes références, variantes Toshiba et OEM à revalider. |
| Corsair | [SSD Toolbox][CO1], [FAQ bridge][CO2] : fonction Secure Erase, interfaces SATA/NVMe/USB SAT et limites RAID. Une présentation marketing d'effacement ne prouve pas le scope. |
| SK hynix | [Drive Manager Easy Kit C3.2.0][SK1] : outil constructeur annoncé. Aucune preuve suffisante ici de méthode et protocole d'effacement par modèle/firmware ; recherche ouverte. |
| Transcend | [SSD Scope manuel][TR1] : Secure Erase Windows/USB bootable, disque entier, pas de partition ; [FAQ v3.8][TR2] fait état de contraintes Windows/SATA. Vérifier modèle et version, pas d'intégration du binaire. |
| ADATA | [SSD Toolbox Guide V10][AD1] : Security Erase et restrictions ; [support][AD2]. Aucun protocole firmware précis prouvé pour tout produit. |
| Lexar | [Fiche SSD NM500, février 2019][LE1] et [support][LE2] listent SSD Dash Secure Erase sur ce modèle ; protocole exact/scope/version non attestés, recherche ouverte. |
| PNY | [Portail officiel SSD][PN1] présente plusieurs toolboxes/firmwares selon produits et Windows ; [licence firmware externe][PN2] limitée. Pas de preuve de protocole d'effacement exploitable ici ; profil non qualifié. |
| HP | [HP Business PCs Secure Erase][HP1] : selon machine/BIOS, HDD/SSD et eMMC optionnelle sur modèles récents ; [Statement of memory volatility][HP2] : instructions propres à la machine. Ne pas déduire prise en charge d'un ancien PC ni modifier le BIOS. |
| Dell | [Data Wipe matrice officielle][DL1] : commandes selon interface (référentiels historiques r1/IEEE 2883) ; [guide Dell Data Wipe][DL2] précise périmètre tous disques internes : incompatible avec un consentement portant sur un seul support si plusieurs présents. Pas de déclenchement via BIOS depuis Vanwa. |
| Lenovo | [ThinkPad Drive Erase Utility][LN1] : anciens modèles et ThinkShield Secure Wipe générations indiquées ; [XClarity OneCLI][LN2] : serveur, topologies RAID/HBA, versions et règles différentes. Aucun appel automatisé. |

## 6. Dépendances, versions, licences et provenance

Les versions suivantes désignent **le catalogue amont Debian trixie
consulté le 28/12/2026**, non la mesure des binaires dans une image
finale. `scripts/build-inside.sh` DEV10 utilise trixie via dépôts
Debian, packages non épinglés à une version immuable : le numéro du
catalogue ne prouve pas celui embarqué dans un artefact précis.
Les hooks testent l'installation de hdparm, nvme-cli et smartmontools,
ainsi que des dépendances Live ; util-linux et nwipe figurent dans
la liste de paquets. Nouveau lot : enregistrer versions Debian exactes
(+ binaire/empreinte, notices et correspondance source) depuis
l'image extraites ou le chroot de compilation, vérifier chemins et
bibliothèques hors ligne. Le manifeste source de l'application ne
remplace pas un inventaire de paquets ; conserver les sources
correspondantes, notices et droits des paquets redistribués (en
particulier GPL/GPL-only). Aucun besoin d'installer un pilote de
diagnostic sur le PC hôte du client pour ce Live AMD64.

| Outil | Version de référence trixie/amont, licence source | Présence/utilisation DEV10 et décision |
|---|---|---|
| hdparm | [9.65+ds-1.1][DP1], [licence hdparm spécifique et composants GPL-2+/BSD-2-Clause][LC1] | Installé requis. IDENTIFY, HPA/DCO, ATA Security/Sanitize, contrôle d'énergie HDD ciblé. Gardes et sorties qualifiés par tests. |
| nvme-cli | [2.13-2][DP2], [principal GPL-2+ avec fichiers GPL-2/LGPL-2.1+][LC2] | Installé requis, parser JSON et log binaire, Format/Sanitize. Vérifier également libnvme version/ABI ; ne pas activer les plugins OEM par défaut. |
| smartmontools | [7.4-3][DP3], [GPL-2+ principal et exceptions GPL-2/LGPL/BSD][LC3] | Installé requis, diagnostics/identité et SMART. Un état SMART favorable ne garantit ni absence de défaut ni succès d'assainissement ; aucun auto-test destructif lors de la découverte. |
| util-linux | [2.41.5-0+deb13u1][DP4], [divers GPL-2+/GPL-2/LGPL/BSD][LC4] | Liste Live, lsblk/findmnt/mount/blockdev et utilitaires. blkdiscard n'est pas intégré comme méthode PURGE ; pas d'appel arbitraire. |
| nwipe | [0.38-1.1][DP5], [GPL-2+/GPL-2/BSD][LC5] | Installé dans liste mais **pas** moteur orchestré ; pas d'auto-sélection ni qualification Vanwa de méthodes nwipe. |
| sg3-utils | [1.48-3~deb13u1][DP6], [notice GPL et BSD (code commun et utilitaires récents)][LC6] ; vérifier licences fichier par fichier avant intégration | Non requis ni moteur DEV10 ; candidat SCSI/SAS, d'abord inquiry/sense/VPD et isolation LUN. |
| sedutil | [1.20.0-2][DP7], [GPL-3+ principal, CC0/Unlicense spécifiques][LC7] | Non requis ni moteur DEV10 ; candidat discovery Opal/Enterprise en lecture seule. Pas de réinitialisation/PSID avant preuve, confinement de secret et tests dédiés. |
| mmc-utils | [0+git20240329.f757f413-1][DP8], [GPL-2/BSD-3-Clause][LC8] | Non requis ni moteur DEV10 ; candidat EXT_CSD/statut eMMC. Contrôler pilote/hw, opérations irréversibles, zones boot/RPMB. |
| openSeaChest | [v26.03.2, juin 2026][V5] (version de référence consultée, pas une prescription « dernière »), [MPL-2.0][V4] | Non intégré. Candidat diagnostic multitransport, bibliothèques et outils d'effacement ; choisir une version après audit avis de sécurité, dépendances/SBOM, signatures ou empreintes, wrapper strict et preuve de compatibilité. |
| Outils OEM | Magician, SeaTools/SeaChest propriétaire distinct d'openSeaChest, Storage Executive, KSM, SST, SSD Utility, SSD Scope, Toolbox/Dashboard, autres. | Références documentaires §5, pas de redistribution actuellement autorisée. Un outil Windows ou firmware bootable n'est pas un composant Linux qualifié, ne pas désassembler ou extraire des commandes non documentées. |

Pour une future intégration d'outil : figer paquet source/binaire et
provenance, arch amd64, hash, notices/sources, parser déterministe et
liste blanche arguments, aucun mode interactif implicite ni option
« tous les disques », journaux expurgés, test sur fixtures isolées,
test réel par modèle/firmware et transport. Les programmes tiers
demeurent des exécutables séparés sous leurs licences respectives ; le
projet Vanwa GPL-3.0-only ne change pas la licence des composants
redistribués. Ne pas déduire une permission de redistribution du seul
fait que le téléchargement est gratuit.

## 7. Prochaines validations ordonnées

1. **P08.7** : repli SSD ATA CLEAR réellement vérifié (preuve de
   capacité, état/absence d'opération native incertaine, identité et
   exclusivité, plan confirmé, écrit/relit tous les octets, journal et
   certificat limités au CLEAR). Intégrer tests et preuve de CI au
   bilan final. La recette physique reste séparée ; pas de succès
   matériel inventé.
2. **P08.9/P08.10** : affiner capacité ATA moderne/AMAC et HPA/DCO,
   relation Security/Sanitize, compatibilité exacte hdparm/firmwares,
   prouver scope véritable et état après interruption natifs. Étudier
   le gel en lecture seule et garder le parcours sûr de recontrôle.
3. **P08.11** : discovery Opal/Enterprise, états de retrait, trace et
   protection des secrets ; n'autoriser action CE/PSID que sur preuves,
   consentement et tests distincts. Aucun dégel automatique.
4. **P08.12/P08.13** : NVMe scopes multipath/contrôleurs/namespaces et
   Per-NS si nécessaire ; vérification plus riche et état après incident ;
   SCSI/SAS et outils multimarques. Refuser toute extension ambiguë de
   scope. Puis USB/SD/bridges/eMMC/UFS selon preuves et licences (§3).
5. **P08.16–19** : profils par modèle/firmware/transport, récupération,
   campagne de recette matérielle avec supports autorisés, contrôles
   documentaires et éventuelle STABLE uniquement après décision.
   Chaque recette consigne preuves de capacité/admissibilité initiales,
   identité (privée), plan, confirmation, résultat et limites ; jamais
   déduite des seuls tests logiciels ou de la présence d'une brochure.

## 8. Sources primaires consultées (28/12/2026)

Les références et dates de consultation s'appliquent à ce document.
Les documents payants, les textes JEDEC non accessibles et les
informations spécifiques de firmware non publiées demeurent des
questions ouvertes, pas des garanties. Sources publiques citées,
aucune copie intégrale ou téléchargement de firmware.

[N1]: https://csrc.nist.gov/pubs/sp/800/88/r2/final "NIST SP 800-88r2, 26 septembre 2025, DOI 10.6028/NIST.SP.800-88r2"
[N2]: https://csrc.nist.gov/News/2025/guidelines-for-media-sanitization-rev-2 "NIST announcement, 2025"
[I1]: https://standards.ieee.org/ieee/2883/10277/ "IEEE 2883-2022, catalogue, texte intégral sous achat/abonnement"
[I2]: https://standards.ieee.org/ieee/2883.1/11015/ "IEEE 2883.1-2025, pratique recommandée, catalogue"
[A1]: https://t13.org/project-last-drafts "T13 ATA Command Set, ACS-5 draft di558r9 19 février 2021 ; référentiel publié INCITS 558-2021 et ACS-6 en développement (https://www.incits.org/news-events/news-coverage/ata-command-set-6-acs6-in-development), texte normatif intégral non validé"
[A2]: https://manpages.debian.org/trixie/hdparm/hdparm.8.en.html "hdparm 9.65, manuel amont redistribué Debian"
[NV1]: https://nvmexpress.org/specifications/ "NVM Express, catalogue officiel ; choisir révision selon matériel et outil, ne pas supposer révision la plus récente"
[NV2]: https://nvmexpress.org/wp-content/uploads/NVM-Express-Base-Specification-Revision-2.3-2025.08.01-Ratified.pdf "NVMe Base 2.3, ratifiée 01/08/2025, Sanitize"
[NV3]: https://manpages.debian.org/trixie/nvme-cli/nvme-format.1.en.html "nvme-cli 2.13, Format NVM, documentation outil"
[NV4]: https://manpages.debian.org/trixie/nvme-cli/nvme-sanitize.1.en.html "nvme-cli 2.13, Sanitize, documentation outil"
[S1]: https://www.t10.org/members/w_sbc4.htm "T10 SBC-4, INCITS 506-2021, historique projets, draft rev 22 15/09/2020 ; texte final intégral non vérifié"
[S2]: https://manpages.debian.org/trixie/sg3-utils/sg_sanitize.8.en.html "sg_sanitize, documentation du projet distribuée Debian"
[S3]: https://manpages.debian.org/trixie/sg3-utils/sg_format.8.en.html "sg_format, documentation du projet distribuée Debian"
[S4]: https://manpages.debian.org/trixie/sg3-utils/sg_write_same.8.en.html "sg_write_same, documentation du projet distribuée Debian"
[T1]: https://www.trustedcomputinggroup.org/resources/documents/storage-work-group-storage-security-subsystem-class-opal "TCG Opal 2.30, 30/01/2025, notamment Revert et interruption §5.1.2"
[T2]: https://www.trustedcomputinggroup.org/resources/documents/tcg-storage-opal-feature-set-psid "TCG PSID v1.00 r1.00, 05/08/2015"
[T3]: https://medias.cdn.trustedcomputinggroup.org/production/TCG_Storage_SSC_Enterprise_v1_01_r1_00_950de6a7dc.pdf "TCG Enterprise SSC 1.01 r1.00, 2015"
[T4]: https://www.trustedcomputinggroup.org/resources/documents/tcg-storage-security-subsystem-class-pyrite "TCG Pyrite SSC"
[M1]: https://www.kernel.org/doc/html/v5.16/driver-api/mmc/mmc-tools.html "Linux 5.16, MMC tooling"
[M2]: https://docs.kernel.org/admin-guide/abi-testing.html "ABI documentation UFS purge_status"
[M3]: https://apac.kioxia.com/en-apac/business/news/2023/20230531-1.html "Kioxia UFS 4.0, annonce 31/05/2023"
[M4]: https://manpages.debian.org/trixie/mmc-utils/mmc.1.en.html "mmc-utils, documentation outil"
[SD1]: https://www.sdcard.org/downloads/pls/ "SD Association Simplified Specifications, conditions"
[SD2]: https://www.sdcard.org/cms/wp-content/themes/sdcard-org/dl.php?f=Part1_Physical_Layer_Simplified_Specification_Ver7.10.pdf "SD Physical Layer Simplified Specification 7.10, copyright 2020"
[U1]: https://manpages.debian.org/trixie/util-linux/blkdiscard.8.en.html "util-linux, discard ordinaire et secure discard"
[SM1]: https://download.semiconductor.samsung.com/resources/data-sheet/Samsung_SSD_860_PRO_Data_Sheet_Rev1_1_10129514061335.pdf "Samsung SSD 860 PRO Data Sheet rev. 1.1"
[SM2]: https://download.semiconductor.samsung.com/resources/software-resources/Samsung_Magician_7_2_0_Installation_Guide_10119994043929.pdf "Samsung Magician Installation Guide 7.2.0, §PSID Revert et Secure Erase"
[SM3]: https://semiconductor.samsung.com/consumer-storage/support/tools/ "Samsung portail firmware (860 PRO RVM02B6Q)"
[SM4]: https://semiconductor.samsung.com/consumer-storage/support/faqs/internalssd-product-information/ "Samsung Internal SSD FAQ"
[V1]: https://www.seagate.com/support/secure-erase-matrix/ "Seagate Secure Data Deletion Matrix"
[V2]: https://github.com/Seagate/openSeaChest/wiki/Sanitizing-Storage-Devices "Mainteneur openSeaChest, état des méthodes et limites ; voir aussi https://github.com/Seagate/openSeaChest/wiki/ATA-Security-Feature et https://github.com/Seagate/openSeaChest/wiki/Sanitize-Feature"
[V3]: https://wwwaem.seagate.com/content/dam/seagate/migrated-assets/www-content/support-content/downloads/seatools/_shared/downloads/100869623_B.pdf "SeaTools User Guide 100869623, rev B mars 2022"
[V4]: https://github.com/Seagate/openSeaChest "openSeaChest officiel, MPL-2.0"
[V5]: https://github.com/Seagate/openSeaChest/releases "openSeaChest releases, v26.03.2 juin 2026"
[WD1]: https://documents.westerndigital.com/content/dam/doc-library/en_us/assets/public/western-digital/collateral/tech-brief/tech-brief-instant-secure-erase-overview.pdf "WD Instant Secure Erase Overview"
[WD2]: https://www.westerndigital.com/solutions/data-security/data-protection "WD Data Protection"
[SD3]: https://downloads.sandisk.com/Dashboard/um/ssddashboard-um-en.pdf "SanDisk SSD Dashboard User Manual"
[SD4]: https://www.sandisk.com/solutions/data-security/data-protection "SanDisk Data Protection"
[MC1]: https://assets.micron.com/adobe/assets/urn%3Aaaid%3Aaem%3A69c6d473-cde6-400f-b740-859700365648/original/as/storageexecutive-user-guide-en.pdf "Micron Storage Executive User Guide"
[MC2]: https://www.micron.com/sales-support/downloads/software-drivers/storage-executive-software "Micron software distribution"
[MC3]: https://content.crucial.com/content/dam/crucial/ssd-products/ssd-family/documents/crucial-firmware-update-generic/crucial-firmware-update-all-fr.pdf "Crucial guide firmware et logiciel Storage Executive"
[K1]: https://media.kingston.com/support/downloads/Kingston_SSD_Manager_User_Guide_A03.pdf "Kingston SSD Manager guide A03"
[K2]: https://www.kingston.com/en/support/technical/ssdmanager "Kingston SSD Manager support"
[K3]: https://media.kingston.com/support/downloads/secure-erase-user-guide_ksm.pdf "Kingston KSM Secure Erase Procedure"
[SI1]: https://www.solidigm.com/support-page/maintenance-tools/ka-00011.html "Solidigm Secure Erase SSDs with Solidigm Tools"
[SI2]: https://www.solidigm.com/support-page/trouble-error-msgs/ka-00062.html "Solidigm Opal Revert"
[SI3]: https://www.solidigm.com/support-page/drivers-downloads/ka-00085.html "Solidigm Storage Tool download"
[KI1]: https://europe.kioxia.com/en-europe/personal/software/ssd-utility.html "Kioxia SSD Utility et CLUF"
[KI2]: https://europe.kioxia.com/content/dam/kioxia/shared/personal/software/ssd-utility/asset/SSD_Utility_62r16_User_Guide_English.pdf "SSD Utility guide v6.2.0.27"
[TO1]: https://europe.kioxia.com/content/dam/kioxia/shared/personal/software/storage-utilities/asset/StorageUtilities311_Manual_ENG.pdf "Toshiba Storage Utilities 3.1.1"
[CO1]: https://www.corsair.com/us/en/explorer/diy-builder/storage/corsair-ssd-toolbox-explained/ "Corsair SSD Toolbox Explained"
[CO2]: https://www.corsair.com/us/en/s/FAQs_Cor_Products_Storage "Corsair Storage FAQ"
[SK1]: https://ssd.skhynix.com/download/ "SK hynix Drive Manager Easy Kit et téléchargements"
[TR1]: https://www.transcend-info.com/Manual/SSDScope/FR/ "Transcend SSD Scope manuel"
[TR2]: https://transcend-info.com/Support/FAQ-1213 "Transcend FAQ SSD Scope v3.8"
[AD1]: https://www.adata.com/upload/AppStore/ADATA%20SSD%20Toolbox_UserGuide_V10_EN.pdf "ADATA SSD Toolbox guide V10"
[AD2]: https://www.adata.com/fr/support/downloads/ "ADATA support"
[LE1]: https://resources.lexar.com/download/214/nm500/1198/lexar-productsheet-ssd-nm500-en-201902.pdf "Lexar NM500 SSD, fiche février 2019"
[LE2]: https://www.lexar.com/global/technical/ "Lexar support technique"
[PN1]: https://www.pny.com/company/support/solid-state-drives "PNY toolboxes, support SSD"
[PN2]: https://www.pny.com/company/support/portable-ssd-firmware-updates "PNY portable SSD firmware EULA"
[HP1]: https://support.hp.com/ca-en/document/ish_7095884-7095936-16 "HP Business PCs Using HP Secure Erase"
[HP2]: https://support.hp.com/us-en/document/ish_7600152-7732260-16 "HP Statement of memory volatility"
[DL1]: https://www.dell.com/support/kbdoc/en-ed/000186133/dell-data-wipe-nist-800-88r1-supported-hard-drive-sanitize-actions "Dell Data Wipe supported storage sanitize actions"
[DL2]: https://www.dell.com/support/kbdoc/en-gb/000146892/dell-data-wipe "Dell Data Wipe"
[LN1]: https://support.lenovo.com/qa/en/downloads/ds019026-thinkpad-drive-erase-utility-for-resetting-the-cryptographic-key-and-erasing-the-solid-state-drive-thinkpad "Lenovo ThinkPad Drive Erase Utility"
[LN2]: https://support.lenovo.com/us/en/solutions/ht511988 "Lenovo XClarity OneCLI secure erase"
[DP1]: https://packages.debian.org/trixie/hdparm
[DP2]: https://packages.debian.org/trixie/nvme-cli
[DP3]: https://packages.debian.org/trixie/smartmontools
[DP4]: https://packages.debian.org/trixie/util-linux
[DP5]: https://packages.debian.org/trixie/nwipe
[DP6]: https://packages.debian.org/trixie/sg3-utils
[DP7]: https://packages.debian.org/trixie/sedutil
[DP8]: https://packages.debian.org/trixie/mmc-utils
[LC1]: https://metadata.ftp-master.debian.org/changelogs/main/h/hdparm/hdparm_9.65%2Bds-1.1_copyright
[LC2]: https://sources.debian.org/src/nvme-cli/2.13-2/debian/copyright/
[LC3]: https://sources.debian.org/src/smartmontools/7.4-3/debian/copyright/
[LC4]: https://metadata.ftp-master.debian.org/changelogs/main/u/util-linux/util-linux_2.41.5-0%2Bdeb13u1_copyright
[LC5]: https://metadata.ftp-master.debian.org/changelogs/main/n/nwipe/nwipe_0.38-1.1_copyright
[LC6]: https://metadata.ftp-master.debian.org/changelogs/main/s/sg3-utils/sg3-utils_1.48-3~deb13u1_copyright
[LC7]: https://metadata.ftp-master.debian.org/changelogs/main/s/sedutil/sedutil_1.20.0-2_copyright
[LC8]: https://metadata.ftp-master.debian.org/changelogs/main/m/mmc-utils/mmc-utils_0%2Bgit20240329.f757f413-1_copyright

### P08.8/P08.9 candidate — logical HDD coverage (not yet released)

Positive modern rotating ATA IDENTIFY capability evidence allows the known
logical HDD path to omit unsupported HPA/AMAC or DCO inquiries only when the
valid current feature record establishes absence. Announced features require
positive read-only capacity evidence; unknown/legacy uses the two existing
positive checks. No capacity setter and no automatic native operation.
The open descriptor, current target inventory and geometry are revalidated
throughout write/readback and initial capacity evidence must match the final
read-only proof. Synthetic fixture validation is not physical qualification.
See `P08.8-P08.9-hdd-revalidation.md`.

## Mise à jour P08.16 — couverture de développement

Voir [P08.16 — profils et preuves outillage](P08.16-models-and-toolchain.md) pour
la distinction entre moteurs existants renforcés, diagnostics candidats et
méthodes non activées, ainsi que l'identité des binaires réellement embarqués.
Les états de recherche ci-dessus ne deviennent pas qualifiés par une fiche
constructeur, un détecteur ou un test simulé.
