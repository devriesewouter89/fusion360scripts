import adsk.core
import adsk.fusion
import traceback
import math

def clean_mm(val_mm):
    """Rondt af op 2 decimalen zonder floating-point ruis en verwijdert overbodige nul-decimalen."""
    rounded = round(val_mm + 1e-7, 2)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:g}"

def get_loop_bbox_area(loop):
    """Berekent de 2D bounding-box oppervlakte van een loop om de grootste (buitenste) lus te vinden."""
    min_x, min_y = float('inf'), float('inf')
    max_x, max_y = float('-inf'), float('-inf')
    for edge in loop.edges:
        bb = edge.boundingBox
        min_x = min(min_x, bb.minPoint.x)
        min_y = min(min_y, bb.minPoint.y)
        max_x = max(max_x, bb.maxPoint.x)
        max_y = max(max_y, bb.maxPoint.y)
    return (max_x - min_x) * (max_y - min_y)

def run(context):
    ui = None
    created_sketches = []
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface
        design = adsk.fusion.Design.cast(app.activeProduct)

        if not design:
            ui.messageBox('Open eerst een 3D-ontwerp in Fusion 360.')
            return

        # 1. Laat de gebruiker de faces selecteren (de kanten met groeven = niet-zichtbare kanten)
        sel_faces = []
        ui.messageBox(
            'Selecteer één voor één de vlakken (faces) van de onderdelen die je wilt exporteren.\n\n'
            'BELANGRIJK: Selecteer telkens de kant WAAR DE GROEVEN ZITTEN (de niet-zichtbare achterkant/binnenkant).\n'
            'Druk op ESC of klik op Annuleren als je klaar bent met selecteren.',
            'Stap 1: Selecteer CNC-vlakken'
        )

        while True:
            try:
                sel = ui.selectEntity('Selecteer het volgende vlak (of druk op ESC om te starten)', 'PlanarFaces')
                if sel:
                    face = adsk.fusion.BRepFace.cast(sel.entity)
                    if face and face not in sel_faces:
                        sel_faces.append(face)
            except:
                break

        if not sel_faces:
            ui.messageBox('Geen vlakken geselecteerd. Script afgebroken.')
            return

        # 2. Vraag om de opslaglocatie voor het DXF-bestand
        file_dlg = ui.createFileDialog()
        file_dlg.isMultiSelectEnabled = False
        file_dlg.title = 'Sla CNC DXF-bestand op (voor Hanssens Hout)'
        file_dlg.filter = 'DXF Bestanden (*.dxf)'
        file_dlg.initialFilename = 'CNC_Uitslag_HanssensHout.dxf'
        if file_dlg.showSave() != adsk.core.DialogResults.DialogOK:
            return
        dxf_path = file_dlg.filename

        # 3. Gebruik de rootComponent direct
        root_comp = design.rootComponent
        sketch_map = {}
        text_items = []

        current_x_offset = 0.0
        spacing = 5.0  # 50 mm tussenruimte tussen onderdelen
        detected_depths = set()

        # 4. Verwerk elk geselecteerd vlak
        for idx, ref_face in enumerate(sel_faces):
            body = ref_face.body
            comp_name = body.name if body.name else f"Onderdeel_{idx+1}"
            
            # Normaalvector van het geselecteerde vlak (wijst naar boven op de CNC)
            _, normal = ref_face.evaluator.getNormalAtPoint(ref_face.pointOnFace)
            origin = ref_face.pointOnFace

            z_axis = normal.copy()
            z_axis.normalize()
            
            ref_vec = adsk.core.Vector3D.create(1, 0, 0) if abs(z_axis.x) < 0.9 else adsk.core.Vector3D.create(0, 1, 0)
            x_axis = z_axis.crossProduct(ref_vec)
            x_axis.normalize()
            y_axis = z_axis.crossProduct(x_axis)
            y_axis.normalize()

            transform = adsk.core.Matrix3D.create()
            transform.setToAlignCoordinateSystems(
                origin, x_axis, y_axis, z_axis,
                adsk.core.Point3D.create(0, 0, 0),
                adsk.core.Vector3D.create(1, 0, 0),
                adsk.core.Vector3D.create(0, 1, 0),
                adsk.core.Vector3D.create(0, 0, 1)
            )

            temp_brep = adsk.fusion.TemporaryBRepManager.get()
            cloned_body = temp_brep.copy(body)
            temp_brep.transform(cloned_body, transform)
            bbox = cloned_body.boundingBox

            part_width = bbox.maxPoint.x - bbox.minPoint.x
            part_thickness_cm = bbox.maxPoint.z - bbox.minPoint.z
            part_thickness_raw = part_thickness_cm * 10.0
            thickness_str = clean_mm(part_thickness_raw)

            shift_x = current_x_offset - bbox.minPoint.x
            shift_y = 0.0 - bbox.minPoint.y
            shift_matrix = adsk.core.Matrix3D.create()
            shift_matrix.translation = adsk.core.Vector3D.create(shift_x, shift_y, 0)
            temp_brep.transform(cloned_body, shift_matrix)

            # STAP A: Zoek het ONDERVLAK (Z = -part_thickness_cm, normaal wijst naar beneden: 0, 0, -1)
            # Op dit vlak staan ALLEEN de echte buitencontour en de echte doorlopende sleuven!
            bottom_loops = []
            for f in cloned_body.faces:
                if f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType:
                    _, f_norm = f.evaluator.getNormalAtPoint(f.pointOnFace)
                    # Check of vlak naar beneden wijst (de zichtzijde op de CNC-tafel)
                    if f_norm.dotProduct(adsk.core.Vector3D.create(0, 0, -1)) > 0.99:
                        dist_from_top_cm = abs(f.pointOnFace.z)
                        if abs(dist_from_top_cm - part_thickness_cm) < 0.02:
                            for loop in f.loops:
                                bottom_loops.append((get_loop_bbox_area(loop), loop))

            # Sorteer de lussen van het ondervlak van groot naar klein:
            # De allergrootste lus is ALTIJD de buitencontour; alle kleinere zijn doorgaande sleuven!
            bottom_loops.sort(key=lambda item: item[0], reverse=True)
            for l_idx, (_, loop) in enumerate(bottom_loops):
                if l_idx == 0:
                    layer_name = f"BUITENCONTOUR_DOORGAAND_({thickness_str}mm)"
                    detected_depths.add((layer_name, "Buitencontour volledig doorfrezen (frees AAN DE BUITENZIJDE van lijn)"))
                else:
                    layer_name = f"BINNEN_SLEUVEN_DOORGAAND_({thickness_str}mm)"
                    detected_depths.add((layer_name, "Doorgaande sleuven/gaten uitfrezen (frees AAN DE BINNENZIJDE van lijn)"))
                
                sketch = get_or_create_sketch(root_comp, sketch_map, created_sketches, layer_name)
                project_loop_edges_to_sketch(loop, sketch)

            # STAP B: Zoek alle TUSSENVLAKKEN die naar boven wijzen (0 < diepte < plaatdikte)
            # Dit zijn uitsluitend de verzonken groeven, pockets en sponningen!
            for f in cloned_body.faces:
                if f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType:
                    _, f_norm = f.evaluator.getNormalAtPoint(f.pointOnFace)
                    if f_norm.dotProduct(adsk.core.Vector3D.create(0, 0, 1)) > 0.99:
                        depth_raw = abs(f.pointOnFace.z) * 10.0
                        if 0.1 <= depth_raw < (part_thickness_raw - 0.1):
                            depth_str = clean_mm(depth_raw)
                            layer_name = f"GROEF_VERZONKEN_{depth_str}mm"
                            detected_depths.add((layer_name, f"Verzonken pocket/groef frezen tot {depth_str} mm diep (binnenzijde lijn)"))
                            sketch = get_or_create_sketch(root_comp, sketch_map, created_sketches, layer_name)
                            for loop in f.loops:
                                project_loop_edges_to_sketch(loop, sketch)

            # Sla het label voor dit onderdeel op
            text_items.append((
                "INFO_EN_LEGENDE",
                current_x_offset,
                -2.5,
                0.8,
                f"{comp_name} ({thickness_str}mm)"
            ))

            current_x_offset += part_width + spacing

        # 5. Voeg de algemene legende en het kader toe
        add_legend_to_sketch(root_comp, sketch_map, created_sketches, text_items, detected_depths, current_x_offset)

        # 6. Exporteer alle geometrie en teksten naar één samengevoegd DXF-bestand
        export_combined_dxf(sketch_map, text_items, dxf_path)

        # 7. Ruim de tijdelijke schetsen netjes op
        for sk in reversed(created_sketches):
            if sk.isValid:
                sk.deleteMe()

        ui.messageBox(
            f'DXF succesvol aangemaakt op:\n{dxf_path}\n\n'
            'Buitencontour (rood), doorgaande sleuven (blauw) en verzonken groeven zijn nu zuiver gescheiden.',
            'Klaar!'
        )

    except:
        for sk in reversed(created_sketches):
            try:
                if sk.isValid:
                    sk.deleteMe()
            except:
                pass
        if ui:
            ui.messageBox('Er is een fout opgetreden:\n{}'.format(traceback.format_exc()))


def get_or_create_sketch(comp, sketch_map, created_sketches, layer_name):
    if layer_name in sketch_map:
        return sketch_map[layer_name]
    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = f"TEMP_CNC_{layer_name}"
    sketch_map[layer_name] = sk
    created_sketches.append(sk)
    return sk


def project_loop_edges_to_sketch(loop, sketch):
    """Tekent alle randen van één specifieke loop op het XY-vlak in de doelschets."""
    lines = sketch.sketchCurves.sketchLines
    arcs = sketch.sketchCurves.sketchArcs
    circles = sketch.sketchCurves.sketchCircles

    for edge in loop.edges:
        geom = edge.geometry
        if geom.curveType == adsk.core.Curve3DTypes.Line3DCurveType:
            p1 = adsk.core.Point3D.create(geom.startPoint.x, geom.startPoint.y, 0)
            p2 = adsk.core.Point3D.create(geom.endPoint.x, geom.endPoint.y, 0)
            if not p1.isEqualTo(p2):
                lines.addByTwoPoints(p1, p2)
        elif geom.curveType == adsk.core.Curve3DTypes.Circle3DCurveType:
            center = adsk.core.Point3D.create(geom.center.x, geom.center.y, 0)
            circles.addByCenterRadius(center, geom.radius)
        elif geom.curveType == adsk.core.Curve3DTypes.Arc3DCurveType:
            p_start = adsk.core.Point3D.create(geom.startPoint.x, geom.startPoint.y, 0)
            p_end = adsk.core.Point3D.create(geom.endPoint.x, geom.endPoint.y, 0)
            eval_curve = edge.evaluator
            _, min_p, max_p = eval_curve.getParameterExtents()
            _, mid_pt_3d = eval_curve.getPointAtParameter((min_p + max_p) / 2.0)
            p_mid = adsk.core.Point3D.create(mid_pt_3d.x, mid_pt_3d.y, 0)
            if not p_start.isEqualTo(p_end):
                arcs.addByThreePoints(p_start, p_mid, p_end)


def add_legend_to_sketch(comp, sketch_map, created_sketches, text_items, detected_depths, x_pos):
    """Plaatst een duidelijke CNC-legende en materiaalkwaliteit-instructie naast de tekeningen."""
    sk = get_or_create_sketch(comp, sketch_map, created_sketches, "INFO_EN_LEGENDE")
    lines = sk.sketchCurves.sketchLines

    y_cursor = 25.0
    line_step = 1.6

    legend_lines = [
        "=== CNC FREESINSTRUCTIES & LEGENDE (HANSSENS HOUT) ===",
        "BELANGRIJK - ZICHTZIJDE & PLAATKWALITEIT:",
        "- De getekende bovenzijde (met alle groeven/pockets) is de NIET-ZICHTBARE kant.",
        "- De onderzijde (liggend op de CNC-tafel) is de ZICHTZIJDE en moet de BESTE KWALITEIT hout zijn.",
        "- Alle buitenmaten zijn netto afgewerkte maten in millimeters.",
        "",
        "LAGEN & FREESDIEPTES:"
    ]

    for layer_name, desc in sorted(detected_depths):
        legend_lines.append(f"- Laag [{layer_name}]: {desc}")

    legend_lines.append("- Laag [INFO_EN_LEGENDE]: Alleen tekst/info (NIET frezen).")

    for text_str in legend_lines:
        if text_str:
            text_items.append(("INFO_EN_LEGENDE", x_pos + 2.0, y_cursor, 0.7, text_str))
        y_cursor -= line_step

    p_tl = adsk.core.Point3D.create(x_pos + 1.0, 26.5, 0)
    p_tr = adsk.core.Point3D.create(x_pos + 125.0, 26.5, 0)
    p_br = adsk.core.Point3D.create(x_pos + 125.0, y_cursor - 0.5, 0)
    p_bl = adsk.core.Point3D.create(x_pos + 1.0, y_cursor - 0.5, 0)
    lines.addByTwoPoints(p_tl, p_tr)
    lines.addByTwoPoints(p_tr, p_br)
    lines.addByTwoPoints(p_br, p_bl)
    lines.addByTwoPoints(p_bl, p_tl)


def export_combined_dxf(sketch_map, text_items, dxf_path):
    """Voegt alle schetsen en teksten samen in één DXF-bestand met behoud van laagnamen."""
    layer_colors = {
        "INFO_EN_LEGENDE": 7,  # Wit/Zwart
    }
    available_colors = [3, 4, 5, 6, 2]  # Groen, Cyaan, Blauw, Magenta, Geel
    color_idx = 0

    for lname in sketch_map.keys():
        if lname not in layer_colors:
            if "BUITENCONTOUR" in lname:
                layer_colors[lname] = 1  # Rood = buitencontour
            elif "BINNEN_SLEUVEN" in lname:
                layer_colors[lname] = 5  # Blauw = interne doorlopende sleuven
            else:
                layer_colors[lname] = available_colors[color_idx % len(available_colors)]
                color_idx += 1

    with open(dxf_path, 'w', encoding='utf-8') as f:
        f.write("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n")

        f.write("0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n")
        for lname, col in layer_colors.items():
            f.write(f"0\nLAYER\n2\n{lname}\n70\n0\n62\n{col}\n6\nCONTINUOUS\n")
        f.write("0\nENDTAB\n0\nENDSEC\n")

        f.write("0\nSECTION\n2\nENTITIES\n")
        for lname, sk in sketch_map.items():
            for line in sk.sketchCurves.sketchLines:
                p1 = line.startSketchPoint.geometry
                p2 = line.endSketchPoint.geometry
                f.write(
                    f"0\nLINE\n8\n{lname}\n"
                    f"10\n{p1.x * 10.0:.4f}\n20\n{p1.y * 10.0:.4f}\n30\n0.0\n"
                    f"11\n{p2.x * 10.0:.4f}\n21\n{p2.y * 10.0:.4f}\n31\n0.0\n"
                )
            for circ in sk.sketchCurves.sketchCircles:
                c = circ.centerSketchPoint.geometry
                r = circ.radius * 10.0
                f.write(
                    f"0\nCIRCLE\n8\n{lname}\n"
                    f"10\n{c.x * 10.0:.4f}\n20\n{c.y * 10.0:.4f}\n30\n0.0\n"
                    f"40\n{r:.4f}\n"
                )
            for arc in sk.sketchCurves.sketchArcs:
                c = arc.centerSketchPoint.geometry
                r = arc.radius * 10.0
                p_start = arc.startSketchPoint.geometry
                p_end = arc.endSketchPoint.geometry
                ang_start = math.degrees(math.atan2(p_start.y - c.y, p_start.x - c.x)) % 360.0
                ang_end = math.degrees(math.atan2(p_end.y - c.y, p_end.x - c.x)) % 360.0
                f.write(
                    f"0\nARC\n8\n{lname}\n"
                    f"10\n{c.x * 10.0:.4f}\n20\n{c.y * 10.0:.4f}\n30\n0.0\n"
                    f"40\n{r:.4f}\n50\n{ang_start:.4f}\n51\n{ang_end:.4f}\n"
                )

        for lname, x_cm, y_cm, h_cm, txt_str in text_items:
            f.write(
                f"0\nTEXT\n8\n{lname}\n"
                f"10\n{x_cm * 10.0:.4f}\n20\n{y_cm * 10.0:.4f}\n30\n0.0\n"
                f"40\n{h_cm * 10.0:.4f}\n1\n{txt_str}\n"
            )

        f.write("0\nENDSEC\n0\nEOF\n")