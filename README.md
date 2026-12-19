# Hidra

Réglages libres pour périphériques Logitech sous Linux — GTK 4, thème sombre façon logiciel gaming.

## Installer

1. Télécharge `Hidra.tar.gz` depuis la [dernière version](https://github.com/Nezz28/hidra/releases/latest).
2. Extrais-le et lance l'installateur :

```bash
tar -xzf Hidra.tar.gz && ./Hidra/install.sh
```

Hidra s'installe pour ton compte, sans `sudo`, et apparaît dans le menu des applications
(ou se lance avec la commande `hidra`). Le script dit s'il manque quelque chose :

- **requis** : `sudo dnf install python3-gobject gtk4 libadwaita python3-cairo` (déjà là sur la plupart des Fedora) ;
- **casques** : `sudo dnf install headsetcontrol` ; si ton casque est trop récent pour la version de ta distribution,
  compile [HeadsetControl](https://github.com/Sapd/HeadsetControl) et mets le binaire dans `~/.local/bin` ;
- **égaliseurs de la communauté** : `sudo dnf install python3-numpy` ;
- **accès aux appareils** : si Solaar ou OpenRGB ne sont pas installés, le script donne la commande (une seule fois,
  avec `sudo`) qui installe la règle `70-hidra.rules`.

Pour désinstaller : `~/.local/share/hidra/uninstall.sh` (tes réglages dans `~/.config/hidra` sont gardés).

Sans installer, depuis ce dossier : `python3 -m hidra`.

## Mises à jour

Hidra installé avec `install.sh` regarde au démarrage s'il existe une version plus récente sur GitHub.
Si oui, un bandeau propose « Mettre à jour » : Hidra télécharge la nouvelle version, la réinstalle comme
`install.sh`, puis propose de redémarrer. Rien n'est envoyé à GitHub à part la demande de la dernière version.

Pour publier une version : augmenter `__version__` dans `hidra/__init__.py`, puis lancer `./release.sh`.

## Licence

GPL-3.0-or-later (voir `LICENSE`). La liste des noms de fonctions HID++ vient du projet
[Solaar](https://github.com/pwr-Solaar/Solaar) (GPL).

## Ce qui est géré

L'interface s'adapte à l'écran : la fenêtre s'ouvre à une taille qui convient (portable 1366×768, 1080p, 1440p…),
les cartes passent sur une seule colonne quand la fenêtre est étroite (même en demi-écran), et le contenu garde une
largeur lisible sur les grands écrans. Les couleurs d'éclairage se choisissent dans une grande palette (zone de
couleur, teinte, code couleur et valeurs R, G, B), avec aperçu en direct sur l'appareil.

**Souris gaming (HID++ 2.0)** — barre de profils toujours visible, et quatre onglets :

- *Sensibilité* : slider DPI à paliers (glisser, cliquer pour essayer en direct), jusqu'à 5 niveaux,
  niveau au démarrage, niveau sniper, fréquence d'interrogation.
- *Boutons* : chaque bouton peut faire un clic, défiler, changer de DPI ou de profil, piloter le multimédia,
  envoyer un raccourci clavier, ou être désactivé.
- *Éclairage* : éteint, couleur fixe, respiration, cycle de couleurs, avec aperçu animé.
- *Réglages* : nom du profil, retour aux réglages d'usine, mode mémoire embarquée / contrôle logiciel.

Tout est écrit dans la mémoire de la souris : ça marche ensuite sur n'importe quel PC, sans Hidra.

Les souris plus récentes (G502 X PLUS…) utilisent un autre format de profils, pas encore compris : Hidra leur
propose la *Sensibilité* et un onglet *Éclairage* expérimental (couleurs et effets gérés par Hidra en arrière-plan,
comme pour les claviers). Le bouton « Rapport » en haut de la page Souris donne un texte à envoyer pour aider à
ajouter les boutons et les profils.

**Casques** — batterie, retour micro, éclairage, mise en veille, annonces vocales, préréglages d'égaliseur,
via [HeadsetControl](https://github.com/Sapd/HeadsetControl) (`sudo dnf install headsetcontrol`).
**Économie de batterie** (coupe l'éclairage et met le casque en veille après 5 min) et **alerte de batterie faible**
(notification sous 20 %, Hidra reste alors en arrière-plan). Le G522 ne permet pas de limiter sa charge.
Égaliseur 10 bandes, et **égaliseurs de la communauté** : recherche dans [AutoEq](https://github.com/jaakkopasanen/AutoEq),
insensible aux espaces et aux fautes ; si ton modèle n'a pas été mesuré, Hidra le dit et montre les plus proches.
Import d'un fichier EqualizerAPO / AutoEq (`ParametricEQ.txt`, `GraphicEQ.txt`) ou collage du texte. Hidra recalcule
le profil en 10 filtres de ±6 dB (la limite du casque) et montre l'écart avant de l'appliquer.
Si la version de ta distribution ne connaît pas ton casque, une version compilée dans `~/.local/bin` est utilisée en priorité.

**Claviers (expérimental, jamais essayé sur un vrai clavier)** — filaires ou sans fil via leur récepteur
(Lightspeed, Unifying, Bolt). Hidra ne propose que ce que le clavier déclare savoir faire, parmi : batterie,
luminosité du rétroéclairage, touches F1-F12 ou multimédia par défaut, touches à désactiver (Windows, Verr. Maj…),
choix du profil actif (M1, M2…), et **couleurs et effets** (couleur fixe, respiration, cycle, vague, ondulation…) par zone ; pour les zones sans ondulation à elles (le logo du G915 X), Hidra l'imite comme G HUB : la zone s'allume à chaque frappe puis s'éteint (Hidra compte les frappes sans jamais regarder les touches).
Pour garder les couleurs choisies, Hidra prend la main sur l'éclairage comme G HUB : il reste alors ouvert en
arrière-plan (fermer la fenêtre ne le quitte pas, il se lance tout seul à la connexion), baisse la lumière quand
le clavier n'est plus utilisé puis l'éteint, et la rallume à la première touche. Le bouton ⏻ de l'accueil quitte
complètement Hidra et rend au clavier son propre éclairage. Les couleurs touche par touche et les touches G ne
sont pas encore gérées. Le bouton « Voir le rapport du clavier » donne un texte à envoyer pour aider à les ajouter.

**Webcams** — tous les réglages UVC (image, exposition, mise au point, cadrage), via V4L2, avec un **aperçu en
direct** pour voir l'effet de chaque réglage (la webcam ne filme que tant que la page est ouverte ; GStreamer requis).

## Sécurité des profils embarqués

Les secteurs de profil sont modifiés octet par octet : les champs non gérés (macros…) sont conservés,
le CRC est recalculé et chaque écriture est relue pour vérification. Les profils d'usine sont en lecture seule.
