# Verwendete Komponenten und Herkunft

Der eigene Server und die Anzeige im Paket sind bearbeitbarer Quellcode. Für den Betrieb der Gesichtserkennung lädt der Installer externe Pakete und Originalmodelle; deren jeweilige Lizenzbedingungen gelten weiter.

- [Python](https://www.python.org/): Laufzeit; der Demo-Server benötigt nur die Standardbibliothek.
- [OpenCV-Python 4.13.0.92](https://pypi.org/project/opencv-python/4.13.0.92/): native Bildverarbeitung und Kameravorschau.
- [NumPy 2.2.6](https://pypi.org/project/numpy/2.2.6/): numerische Bibliothek.
- [OpenCV Zoo, fester Stand](https://github.com/opencv/opencv_zoo/tree/47534e27c9851bb1128ccc0102f1145e27f23f98): YuNet zur Gesichtserkennung und SFace für den lokalen Merkmalsvergleich. Der Downloader lädt und prüft die vollständigen Modelllizenzen, schreibt eine Herkunftsdatei und belässt die Originalgewichte unverändert. YuNet: MIT; SFace: Apache-2.0 laut jeweiligen Modellverzeichnissen.
- [OpenCV Face-Tutorial](https://docs.opencv.org/4.13.0/d0/dd4/tutorial_dnn_face.html): zugrunde liegende APIs. Die konservativeren Schwellen in diesem Projekt sind keine gemessenen Genauigkeitsangaben.
- [Open-Meteo](https://open-meteo.com/en/docs): optionales Wetter. Herkunft wird bei der Wetteranzeige eingeblendet. Persönliche Nutzung nach den jeweils geltenden Bedingungen; kommerzielle Weiterverwendung separat prüfen.
- [Raspberry Pi Kiosk-Anleitung](https://www.raspberrypi.com/tutorials/how-to-use-a-raspberry-pi-in-kiosk-mode/): Grundlage für Chromium-Start unter Raspberry Pi OS mit labwc.

Das Paket enthält weder Gewichte noch eine Kopie von Blueprint.io oder MagicMirror². Es gibt keine versteckten Cloud-Zugangsdaten und keine benötigten Abonnements für den lokalen Grundbetrieb.
