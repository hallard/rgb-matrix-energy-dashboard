"""Sortie vers le framebuffer Linux, pour le HyperPixel 2.1 Round.

Deux profondeurs sont rencontrees selon la pile graphique :

  * 32 bits, pilote historique `bcm2708_fb` (Bookworm, overlays vc4 desactives).
    Le format se lit dans `fbset -i` : « rgba 8/16,8/8,8/0,8/24 » signifie bleu
    en poids faible, donc un ordre BGRA en memoire. PIL sait produire cet ordre
    directement avec le mode brut « BGRX », ce qui evite toute conversion.

  * 16 bits, emulation fbdev de DRM (`vc4drmfb`, overlay
    vc4-kms-dpi-hyperpixel2r). La `rgba 5/11,6/5,5/0,0/0` est du RGB565
    classique. PIL n'a aucun empaqueteur 16 bits depuis RGB, l'empaquetage est
    donc fait avec numpy, ou le decalage des bits et l'endianness sont
    explicites plutot que deduits d'un nom de mode.
"""
import glob
import os
import re


class FramebufferDisplay:
    def __init__(self, device="/dev/fb0"):
        self.device = device
        self.width, self.height, self.bpp = self._probe()
        if self.bpp == 32:
            self._pack = self._pack_bgrx
        elif self.bpp == 16:
            # importe seulement si besoin : le chemin 32 bits ne depend pas de
            # numpy, qui n'est pas installe sur toutes les cartes.
            import numpy
            self._np = numpy
            self._pack = self._pack_rgb565
        else:
            raise RuntimeError(
                "%s est en %d bits par pixel, ce module attend 32 ou 16 bits"
                % (device, self.bpp))
        self._fb = open(device, "wb", buffering=0)

    def _probe(self):
        """Lit la geometrie depuis sysfs plutot que d'appeler fbset, qui n'est
        pas installe partout."""
        base = "/sys/class/graphics/%s" % os.path.basename(self.device)
        size = open(base + "/virtual_size").read().strip()
        bpp = int(open(base + "/bits_per_pixel").read().strip())
        w, h = (int(v) for v in re.split(r"[,x]", size)[:2])
        return w, h, bpp

    @staticmethod
    def _pack_bgrx(img):
        return img.tobytes("raw", "BGRX")

    def _pack_rgb565(self, img):
        np = self._np
        a = np.asarray(img, dtype=np.uint16)
        return (((a[:, :, 0] >> 3) << 11) |
                ((a[:, :, 1] >> 2) << 5) |
                (a[:, :, 2] >> 3)).astype("<u2").tobytes()

    def show(self, img):
        """Envoie une image PIL RGB de la taille de l'ecran."""
        if img.size != (self.width, self.height):
            raise ValueError("image %s, ecran %dx%d"
                             % (img.size, self.width, self.height))
        self._fb.seek(0)
        self._fb.write(self._pack(img))

    def blank(self, on):
        """Reveille la console. Sans cela elle se met en veille au bout de dix
        minutes et efface l'affichage."""
        path = "/sys/class/graphics/%s/blank" % os.path.basename(self.device)
        self._write(path, "0" if on else "4")

    @staticmethod
    def _write(path, value):
        try:
            with open(path, "w") as f:
                f.write(value)
            return True
        except OSError:
            return False  # demande les droits root, sans consequence sinon

    @staticmethod
    def _fbcon():
        """Console virtuelle rattachee au framebuffer, si elle existe."""
        for node in sorted(glob.glob("/sys/class/vtconsole/vtcon*")):
            try:
                if "frame buffer" in open(node + "/name").read():
                    return node
            except OSError:
                pass
        return None

    def takeover(self):
        """Detache la console texte du framebuffer.

        Sans cela le curseur clignotant du prompt de login continue de se
        redessiner par-dessus l'affichage : on voit un tiret parasite
        reapparaitre a intervalle regulier, au meme endroit.
        """
        node = self._fbcon()
        self._detached = bool(node) and self._write(node + "/bind", "0")
        return self._detached

    def release(self):
        """Rend le framebuffer a la console texte."""
        if getattr(self, "_detached", False):
            node = self._fbcon()
            if node:
                self._write(node + "/bind", "1")
            self._detached = False

    def backlight(self, on):
        """Allume ou eteint le retroeclairage.

        Contrairement a une matrice LED, cette dalle a un retroeclairage pilote
        par GPIO, expose dans /sys/class/backlight. Il est binaire : la dalle
        n'annonce qu'un seul niveau de luminosite, on ne peut donc pas la
        tamiser, seulement l'eteindre.
        """
        done = False
        for node in glob.glob("/sys/class/backlight/*"):
            done |= self._write(node + "/bl_power", "0" if on else "4")
            self._write(node + "/brightness", "1" if on else "0")
        return done

    def close(self):
        self.release()
        try:
            self._fb.close()
        except OSError:
            pass
