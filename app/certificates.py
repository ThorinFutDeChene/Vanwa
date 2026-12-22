from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from xml.sax.saxutils import escape
import os, tempfile, shutil
from core import VERSION, new_id, now
from identity import ERASER_NAME

LOGO=Path(__file__).parent/"assets/thorinux_logo.png"
COPPER=colors.HexColor("#C47A2C")

SIMULATION_RESULTS = {
    "SIMULATION": "SIMULATION RÉUSSIE",
    "ÉCHEC": "ÉCHEC DE LA SIMULATION",
    "ANNULATION": "SIMULATION ANNULÉE",
    "ÉCHEC EXPORT": "ÉCHEC D'EXPORT",
}


def result_label(result, demo=True):
    if demo is not True:
        raise PermissionError(
            "Certificat physique interdit dans cette version"
        )

    if result not in SIMULATION_RESULTS:
        raise ValueError(
            "Résultat de simulation non reconnu"
        )

    return SIMULATION_RESULTS[result]


def validate_destination(root):
    root=Path(root)
    if root in (
        Path("/run/vanwa-data/certificat"),
        Path("/run/thorinux-data/certificat"),
    ) and (
        not os.path.ismount(root.parent)
        or not any(
            (root.parent / marker).is_file()
            for marker in (
                ".vanwa-recette",
                ".thorinux-recette",
            )
        )
    ):
        raise OSError("Partition de certificats USB non montée")
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free<20*1024*1024:
        raise OSError("Espace certificats insuffisant (20 Mio minimum)")
    with tempfile.NamedTemporaryFile(dir=root) as f:
        f.write(b"test"); f.flush(); os.fsync(f.fileno())
    return root
def generate(root, disk, primary, pc, start, end, result, detail, demo=True, client="", technician=""):
    label = result_label(result, demo)
    ident=new_id()
    dest=validate_destination(root)/f"{end:%Y-%m-%d}"
    dest.mkdir(exist_ok=True)
    path=dest/(ident+".pdf")
    styles=getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Copper",fontName="Helvetica-Bold",fontSize=12,textColor=COPPER,spaceBefore=13,spaceAfter=5))
    styles.add(ParagraphStyle(name="BodyT",fontName="Helvetica",fontSize=9,leading=12,spaceAfter=3))
    def p(value,style="BodyT"): return Paragraph(escape(str(value)),styles[style])
    story=[Table([[Image(str(LOGO),width=62,height=62),p("THORINUX SYSTEMS","Title")]],colWidths=[77,467])]
    story += [Spacer(1,8),p("RAPPORT DE SIMULATION - NON VALABLE","Heading1"),p(ident)]
    def section(title, rows):
        story.append(p(title,"Copper"))
        t=Table([[p(k),p(v)] for k,v in rows],colWidths=[146,398],hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(0,-1),colors.HexColor("#F2F1EF")),("VALIGN",(0,0),(-1,-1),"TOP"),("LINEBELOW",(0,0),(-1,-1),.3,colors.HexColor("#D4D4D4"))]))
        story.append(t)
    if primary: section("Identification de l’ordinateur",list(pc.items()))
    section("Identification du support",[("Fabricant",disk.brand),("Modèle",disk.model),("N° de série",disk.serial),("Capacité totale",disk.capacity),("Technologie",disk.kind),("Type","Disque système principal (confirmé)" if primary else "Disque secondaire / externe")])
    section("Opération",[("Méthode",disk.method),("Début",start.isoformat(timespec="seconds")),("Fin",end.isoformat(timespec="seconds")),("Durée",str(end-start).split(".")[0]),("Client",client or "Non renseigné"),("Technicien",technician or "Non renseigné"),("Résultat",label),("Contrôle",detail)])
    story += [Spacer(1,15),p("Aucun effacement physique effectué. Document de recette uniquement. Ne constitue pas un certificat d’effacement."),p(f"{ERASER_NAME} v{VERSION}")]
    fd,temp=tempfile.mkstemp(prefix=".rapport-",suffix=".tmp",dir=dest); os.close(fd)
    try:
        SimpleDocTemplate(temp,pagesize=A4,leftMargin=25,rightMargin=25,topMargin=26,bottomMargin=28,title=ident).build(story)
        with open(temp,"rb") as f: os.fsync(f.fileno())
        # UUID unique, no overwrite even on collision
        if path.exists(): raise FileExistsError(path)
        os.rename(temp,path)
        d=os.open(dest,os.O_RDONLY)
        try: os.fsync(d)
        finally: os.close(d)
    finally:
        if os.path.exists(temp): os.unlink(temp)
    return path

def summary(root, records, demo=True):
    if demo is not True:
        raise PermissionError(
            "Récapitulatif physique interdit dans cette version"
        )

    records = list(records)

    for _, result, _ in records:
        result_label(result, demo)

    dest=validate_destination(root)/f"{now():%Y-%m-%d}"
    dest.mkdir(exist_ok=True)
    path=dest/(new_id()+"-RECAP.pdf")
    st=getSampleStyleSheet()
    story=[Image(str(LOGO),width=68,height=68),Paragraph("THORINUX SYSTEMS",st["Title"]),Paragraph("Récapitulatif - SIMULATION - NON VALABLE",st["Heading1"])]
    for disk,result,report in records:
        story.append(Paragraph(escape(f"{disk.model} | {disk.serial} | {result_label(result, demo)} | {report.name if report else 'rapport non enregistré'}"),st["BodyText"]))
        story.append(Spacer(1,8))
    SimpleDocTemplate(str(path),pagesize=A4).build(story)
    return path
