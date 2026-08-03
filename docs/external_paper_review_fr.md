# Revue du manuscrit « Two-layer stochastic MPC for greenhouse under off-take agreements »

Note de relecture adressée au premier auteur. Elle porte uniquement sur ce qui est vérifiable à
partir du manuscrit : équations, tableaux, et arithmétique associée. **Aucun résultat de
simulation n'est utilisé ici.** Les points qui exigent un simulateur sont listés en §7 et traités
ailleurs.

Paramètres relevés : [`external_paper_case_study_parameters.md`](external_paper_case_study_parameters.md).

---

## 1. Points vérifiés conformes

- **Décomposition en deux couches.** La séparation des échelles de temps (climat : minutes-heures ;
  culture : jours-semaines) justifie l'architecture, et le couple horizon fuyant / horizon glissant
  est cohérent avec cette séparation.
- **Modèle de contrat.** L'ensemble des dates de livraison, la normalisation par la surface
  cultivée et la cible cumulée `Y_d^target` sont définis sans ambiguïté. Le passage des jours de
  livraison aux indices horaires (`k = 24d`) raccorde correctement les deux échelles.
- **Fonction de pénalité.** Linéaire par morceaux et convexe, avec la contrainte d'ordre
  `0 ≤ λ_sup < λ_0 ≤ λ_inf` posée explicitement : le problème reste un programme linéaire.
- **Protocole statistique.** Validation croisée K-fold (K=5) pour le modèle d'état ; jeu de 150
  réalisations hors échantillon distinct des scénarios SAA ; présence d'un banc d'essai à prévision
  parfaite.
- **Recouvrement des distributions.** Le recouvrement des distributions de revenu total est
  signalé dans le texte, avec la réserve associée sur cette métrique.
- **Identités comptables des tableaux.** Vérifiées : profit = revenu − électricité − CO₂ −
  pénalité, aux arrondis près, pour les six colonnes des Tableaux 4 et 5 (7,45 ; 13,53 ; 19,22 et
  16,92 ; 20,47).

---

## 2. Incohérence entre le Tableau 4 et le Tableau 5

Le Tableau 4 rapporte l'étude de cas (hiver réel, 16 déc. 2019 – 14 avr. 2020) ; le Tableau 5
rapporte l'ensemble de 150 réalisations. Les deux décrivent la stratégie déterministe. En
reconstituant l'écart-type de l'ensemble à partir des intervalles de confiance publiés,
`σ = (demi-largeur IC / 1,96) × √150`, puis en situant l'étude de cas dans cet ensemble :

| Métrique ($/m²) | Étude de cas (Tab. 4) | Moyenne ensemble (Tab. 5) | σ implicite | **z** |
|---|---|---|---|---|
| Coût électricité | 31,52 | 24,40 | 0,125 | **+57 σ** |
| Coût CO₂ | 2,04 | 1,74 | 0,025 | +12 σ |
| Pénalité | 4,17 | 1,65 | 0,222 | +11 σ |
| Profit | 7,45 | 16,92 | 0,437 | **−22 σ** |

La saison simulée en détail se situe à 57 écarts-types de l'ensemble sur lequel repose la
validation statistique. Un décalage de centrage — ensemble construit autour de la TMY, hiver
2019/20 plus rigoureux — produirait un biais, mais pas un écart de cet ordre. La grandeur en cause
est la variance, non la moyenne.

## 3. Dispersion de l'ensemble

Coefficient de variation implicite sur 150 réalisations météorologiques distinctes :

| Métrique | CV implicite |
|---|---|
| Coût électricité | **0,51 %** |
| Revenu total | 0,56 % |
| Profit | 2,59 % |
| Pénalité | 13,4 % |

Pour une serre chauffée et éclairée sur un cycle hivernal de 120 jours, une variation de 0,51 % du
poste électricité entre réalisations météorologiques implique que ces réalisations diffèrent très
peu. À titre de comparaison, la même grandeur mesurée sur 150 trajectoires dans un autre cadre de
simulation varie de l'ordre de 18 %.

Conséquence directe : avec σ = 0,125 sur une moyenne de 24,40, tout écart supérieur à quelques
centièmes ressort à p < 0,001. Les tests de Welch sont correctement calculés, mais appliqués à un
ensemble de dispersion très faible ; les intervalles étroits et disjoints mesurent alors la
stabilité numérique plutôt que la robustesse météorologique.

Les données nécessaires à la correction sont déjà mobilisées dans le manuscrit : les historiques
Open-Meteo 2022-2025 servent à caractériser l'écart à la TMY. Reconstruire l'ensemble à partir de
cette variabilité interannuelle, vérifier que la saison 2019/20 y tombe, puis rejouer les tests,
fermerait ce point.

## 4. Le chiffre de 81,61 %

La §5.3 indique une augmentation du profit « de plus de 81,61 % ». Ce rapport provient de l'étude
de cas unique (7,45 → 13,53), c'est-à-dire du point situé à −22 σ de l'ensemble. La valeur issue
de l'ensemble est +20,98 %, reprise dans le résumé et la conclusion. Les deux chiffres coexistent
dans le texte sans que leur différence de statut soit explicitée.

---

## 5. Points méthodologiques internes

**5.1 — Trajectoire de référence déterministe sous un plan stochastique.** Une fois `u_ref`
obtenue, les trajectoires d'état de référence `x_ref` sont obtenues en simulant le modèle sous le
seul scénario TMY. La couche haute optimise donc sous incertitude, tandis que la référence suivie
par la couche basse provient d'un déroulé déterministe unique. L'incertitude prise en compte en
amont n'est pas propagée à l'interface entre les couches.

**5.2 — Écart entre le critère optimisé et le critère rapporté.** Le planificateur minimise
`coût des ressources + pénalité contractuelle espérée` ; aucun terme de revenu n'apparaît dans la
fonction objectif. La comparaison entre stratégies porte en revanche sur le profit
(revenu − pénalités − coûts). L'écart de revenu rapporté (−1,54 % pour la stochastique) n'est donc
pas un effet piloté par l'optimisation, ce qui limite l'interprétation causale du gain de profit.

**5.3 — Test non apparié sur des échantillons vraisemblablement appariés.** Si les 150 réalisations
sont communes aux deux stratégies, les échantillons sont appariés et un test de Student sur les
différences serait applicable, avec une variance résiduelle plus faible. Le test de Welch suppose
l'indépendance des deux échantillons. La comparaison de recouvrement d'intervalles de confiance est
par ailleurs une procédure conservatrice ; la référence citée sur ce point le documente.

**5.4 — Formulation de la performance du modèle de substitution.** L'erreur de test est inférieure
à l'erreur d'apprentissage (−1,20 % RMSE, −0,41 % MAE), ce qui est présenté comme démontrant un
modèle « parfaitement généralisé ». Un écart de ce signe et de cet ordre relève de la variabilité
d'échantillonnage ; il documente l'absence de surapprentissage, non l'exactitude. Or le RMSE
annoncé, 0,0166 kg/(m²·jour), représente environ le quart au tiers du taux d'accumulation moyen sur
le cycle. Le biais de ce modèle n'est pas rapporté ; s'il est non nul, il s'intègre sur 120 jours et
devient comparable à une fraction significative de l'obligation de 4,5 kg/m². Rapporter le biais en
plus du RMSE lèverait l'ambiguïté.

**5.5 — RMSE CO₂ du modèle d'état et contraintes dures sur le CO₂.** Le Tableau 2 fixe un minimum
diurne de 500 ppm et un maximum de 750 ppm. Le modèle qui porte ces contraintes a un RMSE de
48,17 ppm, soit environ 10 % du seuil bas et 19 % de la largeur de bande. La satisfaction des
contraintes CO₂ est donc établie à une précision inférieure à ce que la formulation « contrainte
dure » suggère.

**5.6 — Hypothèse sur la prévision court terme.** La couche basse reçoit `w_{k+i|k}` d'un service
météo supposé très précis. L'hypothèse s'applique identiquement aux deux variantes et n'affecte
donc pas le sens de la comparaison, mais elle conditionne les niveaux absolus rapportés. Une
sensibilité à la qualité de cette prévision situerait la portée du résultat.

---

## 5bis. Équilibre économique du contrat

Deux propriétés du modèle contractuel, obtenues en dérivant la valeur marginale d'un kilogramme
supplémentaire à partir des seuls paramètres annoncés (`λ_0 = λ_inf = 10 $/kg`, `λ_sup = 2 $/kg`,
`α = 5 %`, 9 dates).

**5bis.1 — Le taux de pénalité effectif est 9 fois le taux annoncé.** La cible étant cumulée, un
écart apparu à une date est comparé de nouveau à *chaque* date suivante. Un kilogramme manquant
dès la première livraison est donc facturé neuf fois :

| écart apparu à | nombre de facturations | taux effectif déficit | taux effectif excédent |
|---|---|---|---|
| 1ʳᵉ date (j 60) | 9 | **90 $/kg** | 18 $/kg |
| 5ᵉ date (j 88) | 5 | 50 $/kg | 10 $/kg |
| 9ᵉ date (j 116) | 1 | 10 $/kg | 2 $/kg |

`λ_inf = 10 $/kg` est présenté comme « le coût de couverture du grossiste ». Un lecteur en déduit
le coût d'un kilogramme manquant ; le coût réellement imposé par la formulation est de 90 $/kg si
le manque apparaît en début de saison. C'est une conséquence mathématique du choix d'une cible
cumulée, pas une erreur, mais l'écart entre le chiffre annoncé et l'incitation effective n'est pas
discuté.

**5bis.2 — Le contrat est bien plus sévère en début qu'en fin de saison, par deux mécanismes qui
se composent.** Outre les 9 facturations ci-dessus, la bande de tolérance étant *relative* à une
cible cumulée croissante, sa largeur absolue passe de ±0,025 kg/m² à la première date à
±0,225 kg/m² à la dernière. Un écart absolu donné est donc simultanément plus souvent facturé et
moins souvent absorbé par la bande en début de saison. Si cette sévérité croissante vers l'amont
est voulue, elle mérite d'être énoncée ; sinon, une bande à largeur absolue constante la
supprimerait.

**5bis.3 — Objectif et métrique de comparaison divergent sur l'excédent.** Au-dessus de la bande,
un kilogramme supplémentaire :

- pour le planificateur (`min` coût + pénalité) vaut **−λ_sup × n_d**, toujours négatif ;
- pour le profit rapporté vaut **λ_0 − λ_sup × n_d**, positif tant que `n_d < λ_0/λ_sup = 5`.

Sur les **quatre dernières dates**, produire davantage est donc pénalisé par l'optimiseur et
récompensé par la métrique qui départage les stratégies.

Ce n'est pas théorique. En décomposant les pénalités rapportées (`10·S + 2·P = pénalité`, avec
`S + P` déduit de l'écart absolu moyen × 9) :

| stratégie | écart total | dont déficit | dont **excédent** | pénalité |
|---|---|---|---|---|
| déterministe | 0,485 kg/m² | 0,085 (18 %) | **0,400 (82 %)** | 1,65 |
| stochastique | 0,338 kg/m² | 0,064 (19 %) | **0,274 (81 %)** | 1,19 |

Les deux stratégies opèrent à plus de 80 % en excédent, c'est-à-dire précisément dans la zone où
objectif et métrique divergent. L'écart de revenu rapporté (44,70 contre 44,01, soit 0,69 $/m²)
correspond, en ordre de grandeur et en signe, à l'excédent supplémentaire de la déterministe
(0,126 kg/m² × 10 $/kg = 1,26 $/m²). Autrement dit, **la déterministe obtient un revenu supérieur
parce qu'elle s'écarte davantage de l'objectif qu'elle est censée minimiser** — l'avantage de
revenu n'est pas un résultat de contrôle, mais un sous-produit de la divergence entre les deux
critères.

Deux façons de fermer ce point : soit intégrer le revenu dans l'objectif du planificateur, soit
comparer les stratégies sur le critère qu'elles optimisent réellement (coût + pénalité) et traiter
le profit comme une grandeur descriptive.

---

## 6. Points de modélisation à préciser

**6.1 — Bornes climatiques (Tableau 2).**
- Le minimum diurne est fixé à 24 °C pour un maximum de 26 °C, soit une bande de 2 °C avec un
  plancher élevé sur un cycle hivernal. Ce plancher conditionne fortement la consommation de
  chauffage et n'est pas justifié dans le texte.
- Le maximum nocturne (24 °C) coïncide avec le minimum diurne (24 °C) ; combiné au plancher
  nocturne de 16 °C, cela impose une montée de 8 °C à 07:00 chaque jour. Le coût de ce transitoire
  quotidien n'est pas discuté.
- Un minimum d'humidité relative de 55 % en contrainte dure est peu courant ; la borne
  habituellement contraignante est le maximum.

**6.2 — Décomposition du poste électricité.** Les tableaux rapportent « électricité », « CO₂ » et
« pénalité ». Le système de chauffage fait 210 W/m² ; s'il est électrique, il est agrégé au poste
électricité sans distinction. La part du gain de 13,93 % attribuable au déplacement de charge de
l'éclairage ne peut alors pas être séparée de celle du chauffage, alors que le déplacement de
charge est le mécanisme invoqué. Une ventilation éclairage / chauffage rendrait ce mécanisme
vérifiable.

**6.3 — Coût de la ventilation.** `u_vent` figure dans le vecteur de commande, mais le vecteur de
prix `p_k` ne comporte que l'électricité et le CO₂. L'ouverture des ouvrants est donc sans coût
direct dans l'objectif, alors qu'elle dissipe chaleur et CO₂ facturés par ailleurs. L'effet est
capté indirectement via les états ; l'asymétrie mérite d'être mentionnée.

**6.4 — Sensibilité aux ratios de prix.** Le résultat dépend des rapports `λ_inf/λ_0` et
`λ_sup/λ_0`, posés par hypothèse (`λ_0 = λ_inf = 10 $/kg`, `λ_sup = 2 $/kg`) plutôt que tirés de
contrats observés. Aucune sensibilité à ces rapports n'est rapportée.

**6.5 — Écart de 19 % sur l'électricité entre les deux variantes.** Les deux couches sont
identiques ; seul l'ensemble de scénarios de la couche haute diffère, et la variante déterministe
replanifie également toutes les 24 h avec retour d'état. Le mécanisme par lequel ce seul changement
produit 19 % d'écart sur l'électricité gagnerait à être détaillé au-delà de la formulation
« consignes plus prudentes » — par exemple en montrant les trajectoires de consigne des deux
variantes sur une même fenêtre.

---

## 7. Hors périmètre de cette note

Les points suivants exigent un simulateur et ne sont pas traités ici :

- sensibilité du résultat à la spécification du modèle de serre lui-même ;
- transférabilité du gain à une autre installation ou une autre saison ;
- reproduction numérique des valeurs des tableaux, qui suppose le modèle d'état identifié, les
  coefficients du modèle de substitution et les tirages de scénarios.

---

## 8. Synthèse

Les équations, le modèle de contrat et l'architecture sont conformes à ce qui est annoncé, et les
identités comptables des tableaux sont vérifiées. Le point déterminant porte sur l'ensemble de
validation : sa dispersion est inférieure d'environ un ordre de grandeur à ce qu'implique une
variabilité météorologique interannuelle, et il exclut l'étude de cas présentée dans le même
article à 57 σ. Les intervalles de confiance et les valeurs p qui en découlent ne caractérisent
donc pas la robustesse météorologique.

Actions proposées, par ordre d'effet :

1. Reconstruire l'ensemble à partir de la variabilité interannuelle réelle (Open-Meteo 2022-2025,
   déjà mobilisé), vérifier que la saison 2019/20 s'y situe, rejouer les tests.
2. Utiliser un test apparié sur les différences, les réalisations étant communes aux deux
   stratégies.
2bis. Aligner le critère de comparaison sur le critère optimisé (§5bis.3) : l'avantage de revenu
   de la déterministe provient de sa plus grande déviation par rapport à l'objectif lui-même.
2ter. Énoncer le taux de pénalité **effectif** (§5bis.1) : la cible cumulée facture jusqu'à neuf
   fois un même écart, soit 90 $/kg là où le texte annonce 10 $/kg.
3. Expliciter le statut du chiffre de 81,61 % (réalisation unique) par rapport au +20,98 %
   (ensemble), ou ne conserver que le second.
4. Décomposer le poste électricité en éclairage et chauffage.
5. Rapporter le biais du modèle de substitution en plus du RMSE, et reformuler la conclusion sur la
   généralisation.
6. Justifier le plancher diurne de 24 °C ; ajouter une sensibilité aux ratios de prix.
7. Aligner `x_ref` sur le plan stochastique, ou expliciter pourquoi une référence déterministe est
   suffisante.
