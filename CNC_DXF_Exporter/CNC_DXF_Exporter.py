import adsk.core
import adsk.fusion
import traceback
import math

_selected_faces = []
_handlers = []

def clean_mm(val_mm):
    """Rondt af op 2 decimalen zonder floating-point ruis en verwijdert overbodige nul-decimalen."""
    rounded = round(val_mm + 1e-7, 2)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:g}"

def get_loop_bbox_area(loop):
    """Berekent de 2D bounding-box oppervlakte van een loop."""
    min_x, min_y = float('inf'), float('inf')
    max_x, max_y = float('-inf'), float('-inf')
    for edge in loop.edges:
        bb = edge.boundingBox
        min_x = min(min_x, bb.minPoint.x)
        min_y = min(min_y, bb.minPoint.y)
        max_x = max(max_x, bb.maxPoint.x)
        max_y = max(max_y, bb.maxPoint.y)
    return (max_x - min_x) * (max_y - min_y)


class SheetSettingsCommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def __init__(self):
        super().__init__()

    def notify(self, args):
        try:
            cmd = args.command
            inputs = cmd.commandInputs

            preset_drop = inputs.addDropDownCommandInput(
                'preset_size', 'Standaard plaatmaat', adsk.core.DropDownStyles.TextListDropDownStyle
            )
            preset_drop.listItems.add('2500 x 1250 mm (Standaard multiplex)', True)
            preset_drop.listItems.add('3050 x 1220 mm (Lang formaat)', False)
            preset_drop.listItems.add('3100 x 1530 mm (Groot formaat okoumé)', False)
            preset_drop.listItems.add('2440 x 1220 mm (4x8 voet)', False)
            preset_drop.listItems.add('Aangepaste afmeting', False)

            inputs.addValueInput('sheet_width', 'Plaatlengte (X)', 'mm', adsk.core.ValueInput.createByReal(250.0))
            inputs.addValueInput('sheet_height', 'Plaatbreedte (Y)', 'mm', adsk.core.ValueInput.createByReal(125.0))
            inputs.addValueInput('part_spacing', 'Afstand tussen onderdelen', 'mm', adsk.core.ValueInput.createByReal(1.5))
            inputs.addValueInput('edge_margin', 'Veiligheidsmarge plaatrand', 'mm', adsk.core.ValueInput.createByReal(1.0))

            inputs.addBoolValueInput('allow_rotation', '90° rotatie toestaan (voor maximale vulling)', True, '', True)
            inputs.addBoolValueInput('auto_straighten', 'Schuine onderdelen automatisch recht leggen op langste zijde', True, '', True)

            on_input_changed = SheetInputChangedHandler()
            cmd.inputChanged.add(on_input_changed)
            _handlers.append(on_input_changed)

            on_execute = SheetCommandExecuteHandler()
            cmd.execute.add(on_execute)
            _handlers.append(on_execute)

            on_destroy = SheetCommandDestroyHandler()
            cmd.destroy.add(on_destroy)
            _handlers.append(on_destroy)

        except:
            app = adsk.core.Application.get()
            app.userInterface.messageBox('Fout bij opbouwen dialoogvenster:\n{}'.format(traceback.format_exc()))


class SheetInputChangedHandler(adsk.core.InputChangedEventHandler):
    def __init__(self):
        super().__init__()

    def notify(self, args):
        try:
            changed_input = args.input
            if changed_input.id == 'preset_size':
                inputs = args.inputs
                w_input = adsk.core.ValueCommandInput.cast(inputs.itemById('sheet_width'))
                h_input = adsk.core.ValueCommandInput.cast(inputs.itemById('sheet_height'))
                selected_text = changed_input.selectedItem.name

                if '2500 x 1250' in selected_text:
                    w_input.value = 250.0
                    h_input.value = 125.0
                elif '3050 x 1220' in selected_text:
                    w_input.value = 305.0
                    h_input.value = 122.0
                elif '3100 x 1530' in selected_text:
                    w_input.value = 310.0
                    h_input.value = 153.0
                elif '2440 x 1220' in selected_text:
                    w_input.value = 244.0
                    h_input.value = 122.0
        except:
            pass


class SheetCommandDestroyHandler(adsk.core.CommandEventHandler):
    def __init__(self):
        super().__init__()

    def notify(self, args):
        adsk.terminate()


class SheetCommandExecuteHandler(adsk.core.CommandEventHandler):
    def __init__(self):
        super().__init__()

    def notify(self, args):
        try:
            inputs = args.command.commandInputs
            sheet_w_cm = adsk.core.ValueCommandInput.cast(inputs.itemById('sheet_width')).value
            sheet_h_cm = adsk.core.ValueCommandInput.cast(inputs.itemById('sheet_height')).value
            spacing_cm = adsk.core.ValueCommandInput.cast(inputs.itemById('part_spacing')).value
            margin_cm = adsk.core.ValueCommandInput.cast(inputs.itemById('edge_margin')).value
            allow_rot = adsk.core.BoolValueCommandInput.cast(inputs.itemById('allow_rotation')).value
            auto_straighten = adsk.core.BoolValueCommandInput.cast(inputs.itemById('auto_straighten')).value

            process_and_export_nested_dxf(
                _selected_faces, sheet_w_cm, sheet_h_cm, spacing_cm, margin_cm, allow_rot, auto_straighten
            )
        except:
            app = adsk.core.Application.get()
            app.userInterface.messageBox('Fout tijdens verwerking:\n{}'.format(traceback.format_exc()))


def run(context):
    global _selected_faces
    _selected_faces = []
    ui = None
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface
        design = adsk.fusion.Design.cast(app.activeProduct)

        if not design:
            ui.messageBox('Open eerst een 3D-ontwerp in Fusion 360.')
            return

        ui.messageBox(
            'Selecteer één voor één de vlakken (faces) van de onderdelen die je wilt exporteren.\n\n'
            'BELANGRIJK: Selecteer telkens de kant WAAR DE GROEVEN ZITTEN (de niet-zichtbare achterkant/binnenkant).\n'
            'Druk op ESC als je klaar bent met selecteren om de plaatinstellingen te openen.',
            'Stap 1: Selecteer CNC-vlakken'
        )

        while True:
            try:
                sel = ui.selectEntity('Selecteer het volgende vlak (of druk op ESC voor plaatinstellingen)', 'PlanarFaces')
                if sel:
                    face = adsk.fusion.BRepFace.cast(sel.entity)
                    if face and face not in _selected_faces:
                        _selected_faces.append(face)
            except:
                break

        if not _selected_faces:
            ui.messageBox('Geen vlakken geselecteerd. Script afgebroken.')
            return

        cmd_def = ui.commandDefinitions.itemById('CNC_Nesting_Settings_Cmd')
        if cmd_def:
            cmd_def.deleteMe()
        cmd_def = ui.commandDefinitions.addButtonDefinition(
            'CNC_Nesting_Settings_Cmd', 'Plaatgrootte & Nesting Instellingen', 'Stel plaatmaat en freesafstand in'
        )

        on_created = SheetSettingsCommandCreatedHandler()
        cmd_def.commandCreated.add(on_created)
        _handlers.append(on_created)

        cmd_def.execute()
        adsk.autoTerminate(False)

    except:
        if ui:
            ui.messageBox('Er is een fout opgetreden:\n{}'.format(traceback.format_exc()))


def find_minimum_bbox_angle(part_body, temp_brep):
    """
    Zoekt de exacte hoek (0° - 180°) waarbij het onderdeel de kleinst mogelijke
    rechthoekige bounding box heeft (zodat lange/schuine latten kaarsrecht komen te liggen).
    """
    candidate_angles = {0.0, 90.0}
    for edge in part_body.edges:
        geom = edge.geometry
        if geom.curveType == adsk.core.Curve3DTypes.Line3DCurveType:
            dx = geom.endPoint.x - geom.startPoint.x
            dy = geom.endPoint.y - geom.startPoint.y
            if math.hypot(dx, dy) > 0.5:  # Randen langer dan 5 mm
                deg = round(math.degrees(math.atan2(dy, dx)) % 180.0, 4)
                candidate_angles.add(deg)

    best_deg = 0.0
    best_area = float('inf')

    for deg in candidate_angles:
        test_copy = temp_brep.copy(part_body)
        if abs(deg) > 1e-5:
            rot_m = adsk.core.Matrix3D.create()
            rot_m.setToRotation(math.radians(-deg), adsk.core.Vector3D.create(0, 0, 1), adsk.core.Point3D.create(0, 0, 0))
            temp_brep.transform(test_copy, rot_m)
        bb = test_copy.boundingBox
        w = bb.maxPoint.x - bb.minPoint.x
        h = bb.maxPoint.y - bb.minPoint.y
        area = w * h
        if area < best_area - 1e-4 or (abs(area - best_area) <= 1e-4 and w > h):
            best_area = area
            best_deg = -deg

    return best_deg


def run_single_packing_pass(ordered_parts, sheet_w, sheet_h, spacing, margin, allow_rotation):
    """Voert één volledige Guillotine-packing pass uit voor een gegeven volgorde van onderdelen."""
    usable_w = sheet_w - 2 * margin
    usable_h = sheet_h - 2 * margin
    sheets_free_rects = []
    placements = {}

    for p_idx, part in ordered_parts:
        pw, ph = part['w'], part['h']
        fits_normal = (pw <= usable_w and ph <= usable_h)
        fits_rotated = allow_rotation and (ph <= usable_w and pw <= usable_h)
        oversized = (not fits_normal and not fits_rotated)

        placed = False

        for s_idx, free_rects in enumerate(sheets_free_rects):
            best_score = float('inf')
            best_rect_idx = -1
            best_rot = False

            for r_idx, (fx, fy, fw, fh) in enumerate(free_rects):
                if pw <= fw and ph <= fh:
                    rem_area = (fw * fh) - (pw * ph)
                    short_side = min(fw - pw, fh - ph)
                    score = rem_area * 0.1 + short_side
                    if score < best_score:
                        best_score = score
                        best_rect_idx = r_idx
                        best_rot = False

                if allow_rotation and ph <= fw and pw <= fh:
                    rem_area = (fw * fh) - (ph * pw)
                    short_side = min(fw - ph, fh - pw)
                    score = rem_area * 0.1 + short_side
                    if score < best_score:
                        best_score = score
                        best_rect_idx = r_idx
                        best_rot = True

            if best_rect_idx != -1:
                fx, fy, fw, fh = free_rects.pop(best_rect_idx)
                used_w = ph if best_rot else pw
                used_h = pw if best_rot else ph

                placements[p_idx] = {
                    'sheet_idx': s_idx,
                    'x': margin + fx,
                    'y': margin + fy,
                    'rotated_90': best_rot,
                    'oversized': oversized
                }

                rem_w = fw - used_w - spacing
                rem_h = fh - used_h - spacing

                if rem_w > 0 and rem_h > 0:
                    if fw * rem_h >= rem_w * fh:
                        free_rects.append([fx + used_w + spacing, fy, rem_w, used_h])
                        free_rects.append([fx, fy + used_h + spacing, fw, rem_h])
                    else:
                        free_rects.append([fx + used_w + spacing, fy, rem_w, fh])
                        free_rects.append([fx, fy + used_h + spacing, used_w, rem_h])
                elif rem_w > 0:
                    free_rects.append([fx + used_w + spacing, fy, rem_w, fh])
                elif rem_h > 0:
                    free_rects.append([fx, fy + used_h + spacing, fw, rem_h])

                placed = True
                break

        if not placed:
            new_s_idx = len(sheets_free_rects)
            rot = False
            if not fits_normal and fits_rotated:
                rot = True
            elif fits_normal and fits_rotated:
                if (usable_w >= usable_h) != (pw >= ph):
                    rot = True

            used_w = ph if rot else pw
            used_h = pw if rot else ph

            placements[p_idx] = {
                'sheet_idx': new_s_idx,
                'x': margin,
                'y': margin,
                'rotated_90': rot,
                'oversized': oversized
            }

            new_free = []
            rem_w = usable_w - used_w - spacing
            rem_h = usable_h - used_h - spacing

            if rem_w > 0 and rem_h > 0:
                if usable_w * rem_h >= rem_w * usable_h:
                    new_free.append([used_w + spacing, 0.0, rem_w, used_h])
                    new_free.append([0.0, used_h + spacing, usable_w, rem_h])
                else:
                    new_free.append([used_w + spacing, 0.0, rem_w, usable_h])
                    new_free.append([0.0, used_h + spacing, used_w, rem_h])
            elif rem_w > 0:
                new_free.append([used_w + spacing, 0.0, rem_w, usable_h])
            elif rem_h > 0:
                new_free.append([0.0, used_h + spacing, usable_w, rem_h])

            sheets_free_rects.append(new_free)

    num_sheets = len(sheets_free_rects)
    last_sheet_max_y = max(
        (placements[i]['y'] + (parts_dict[i]['w'] if placements[i]['rotated_90'] else parts_dict[i]['h']))
        for i in placements if placements[i]['sheet_idx'] == num_sheets - 1
    )
    score = (num_sheets * 100000.0) + last_sheet_max_y
    return num_sheets, score, placements


parts_dict = {}

def nest_parts_into_sheets(parts, sheet_w, sheet_h, spacing, margin, allow_rotation):
    """
    Test verschillende sorteermethodes (langste zijde, oppervlakte, omtrek, breedte)
    en kiest de meest compacte orthogonal nesting (0° / 90° op rechte stukken).
    """
    global parts_dict
    indexed = list(enumerate(parts))
    parts_dict = dict(indexed)

    strategies = [
        sorted(indexed, key=lambda x: max(x[1]['w'], x[1]['h']), reverse=True),
        sorted(indexed, key=lambda x: x[1]['w'] * x[1]['h'], reverse=True),
        sorted(indexed, key=lambda x: x[1]['w'] + x[1]['h'], reverse=True),
        sorted(indexed, key=lambda x: min(x[1]['w'], x[1]['h']), reverse=True),
    ]

    best_num_sheets = float('inf')
    best_score = float('inf')
    best_placements = None

    for strat in strategies:
        n_sheets, score, placements = run_single_packing_pass(
            strat, sheet_w, sheet_h, spacing, margin, allow_rotation
        )
        if score < best_score:
            best_score = score
            best_num_sheets = n_sheets
            best_placements = placements

    for idx, p in enumerate(parts):
        res = best_placements[idx]
        p['sheet_idx'] = res['sheet_idx']
        p['x'] = res['x']
        p['y'] = res['y']
        p['rotated_90'] = res['rotated_90']
        p['oversized'] = res['oversized']

    return best_num_sheets


def process_and_export_nested_dxf(sel_faces, sheet_w_cm, sheet_h_cm, spacing_cm, margin_cm, allow_rot, auto_straighten):
    app = adsk.core.Application.get()
    ui = app.userInterface
    design = adsk.fusion.Design.cast(app.activeProduct)
    root_comp = design.rootComponent

    file_dlg = ui.createFileDialog()
    file_dlg.isMultiSelectEnabled = False
    file_dlg.title = 'Sla geneste CNC DXF op (voor Hanssens Hout)'
    file_dlg.filter = 'DXF Bestanden (*.dxf)'
    file_dlg.initialFilename = 'CNC_Genest_HanssensHout.dxf'
    if file_dlg.showSave() != adsk.core.DialogResults.DialogOK:
        return
    dxf_path = file_dlg.filename

    created_sketches = []
    sketch_map = {}
    text_items = []
    detected_depths = set()
    temp_brep = adsk.fusion.TemporaryBRepManager.get()

    try:
        prepared_parts = []
        for idx, ref_face in enumerate(sel_faces):
            body = ref_face.body
            comp_name = body.name if body.name else f"Onderdeel_{idx+1}"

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

            cloned_body = temp_brep.copy(body)
            temp_brep.transform(cloned_body, transform)

            bbox = cloned_body.boundingBox
            shift0 = adsk.core.Matrix3D.create()
            shift0.translation = adsk.core.Vector3D.create(-bbox.minPoint.x, -bbox.minPoint.y, 0)
            temp_brep.transform(cloned_body, shift0)

            straighten_deg = 0.0
            if auto_straighten:
                straighten_deg = find_minimum_bbox_angle(cloned_body, temp_brep)
                if abs(straighten_deg) > 1e-5:
                    s_mat = adsk.core.Matrix3D.create()
                    s_mat.setToRotation(math.radians(straighten_deg), adsk.core.Vector3D.create(0, 0, 1), adsk.core.Point3D.create(0, 0, 0))
                    temp_brep.transform(cloned_body, s_mat)
                    bbox = cloned_body.boundingBox
                    shift1 = adsk.core.Matrix3D.create()
                    shift1.translation = adsk.core.Vector3D.create(-bbox.minPoint.x, -bbox.minPoint.y, 0)
                    temp_brep.transform(cloned_body, shift1)

            bbox = cloned_body.boundingBox
            part_thickness_cm = bbox.maxPoint.z - bbox.minPoint.z

            true_area_cm2 = 0.0
            for f in cloned_body.faces:
                if f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType:
                    _, f_norm = f.evaluator.getNormalAtPoint(f.pointOnFace)
                    if f_norm.dotProduct(adsk.core.Vector3D.create(0, 0, -1)) > 0.99:
                        if abs(abs(f.pointOnFace.z) - part_thickness_cm) < 0.02:
                            true_area_cm2 += f.area

            prepared_parts.append({
                'name': comp_name,
                'body': cloned_body,
                'w': bbox.maxPoint.x - bbox.minPoint.x,
                'h': bbox.maxPoint.y - bbox.minPoint.y,
                'true_area': true_area_cm2 if true_area_cm2 > 0 else (bbox.maxPoint.x - bbox.minPoint.x) * (bbox.maxPoint.y - bbox.minPoint.y),
                'thickness_cm': part_thickness_cm,
                'straighten_deg': straighten_deg
            })

        total_sheets = nest_parts_into_sheets(
            prepared_parts, sheet_w_cm, sheet_h_cm, spacing_cm, margin_cm, allow_rot
        )

        sheet_gap_x = 20.0
        oversized_warnings = []

        for part in prepared_parts:
            c_body = part['body']
            s_idx = part['sheet_idx']
            sheet_origin_x = s_idx * (sheet_w_cm + sheet_gap_x)

            final_w = part['h'] if part['rotated_90'] else part['w']
            final_h = part['w'] if part['rotated_90'] else part['h']

            if part.get('oversized'):
                oversized_warnings.append(f"{part['name']} ({clean_mm(final_w*10)}x{clean_mm(final_h*10)} mm)")

            if part['rotated_90']:
                rot_matrix = adsk.core.Matrix3D.create()
                rot_matrix.setToRotation(
                    math.pi / 2.0,
                    adsk.core.Vector3D.create(0, 0, 1),
                    adsk.core.Point3D.create(0, 0, 0)
                )
                temp_brep.transform(c_body, rot_matrix)
                r_bbox = c_body.boundingBox
                rezero = adsk.core.Matrix3D.create()
                rezero.translation = adsk.core.Vector3D.create(-r_bbox.minPoint.x, -r_bbox.minPoint.y, 0)
                temp_brep.transform(c_body, rezero)

            final_shift = adsk.core.Matrix3D.create()
            final_shift.translation = adsk.core.Vector3D.create(sheet_origin_x + part['x'], part['y'], 0)
            temp_brep.transform(c_body, final_shift)

            part_thickness_cm = part['thickness_cm']
            part_thickness_raw = part_thickness_cm * 10.0
            thickness_str = clean_mm(part_thickness_raw)

            bottom_loops = []
            for f in c_body.faces:
                if f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType:
                    _, f_norm = f.evaluator.getNormalAtPoint(f.pointOnFace)
                    if f_norm.dotProduct(adsk.core.Vector3D.create(0, 0, -1)) > 0.99:
                        if abs(abs(f.pointOnFace.z) - part_thickness_cm) < 0.02:
                            for loop in f.loops:
                                bottom_loops.append((get_loop_bbox_area(loop), loop))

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

            for f in c_body.faces:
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

            rot_tag = " [90°]" if part['rotated_90'] else ""
            text_items.append((
                "INFO_EN_LEGENDE",
                sheet_origin_x + part['x'] + 0.5,
                part['y'] + 0.5,
                0.6,
                f"{part['name']}{rot_tag}"
            ))

        info_sk = get_or_create_sketch(root_comp, sketch_map, created_sketches, "INFO_EN_LEGENDE")
        info_lines = info_sk.sketchCurves.sketchLines

        sheet_area = sheet_w_cm * sheet_h_cm
        for s_idx in range(total_sheets):
            sx = s_idx * (sheet_w_cm + sheet_gap_x)
            p1 = adsk.core.Point3D.create(sx, 0, 0)
            p2 = adsk.core.Point3D.create(sx + sheet_w_cm, 0, 0)
            p3 = adsk.core.Point3D.create(sx + sheet_w_cm, sheet_h_cm, 0)
            p4 = adsk.core.Point3D.create(sx, sheet_h_cm, 0)
            info_lines.addByTwoPoints(p1, p2)
            info_lines.addByTwoPoints(p2, p3)
            info_lines.addByTwoPoints(p3, p4)
            info_lines.addByTwoPoints(p4, p1)

            used_area = sum(p['true_area'] for p in prepared_parts if p['sheet_idx'] == s_idx)
            pct = round((used_area / sheet_area) * 100.0, 1)

            text_items.append((
                "INFO_EN_LEGENDE",
                sx,
                sheet_h_cm + 2.0,
                1.5,
                f"PLAAT {s_idx + 1} van {total_sheets} ({clean_mm(sheet_w_cm*10)} x {clean_mm(sheet_h_cm*10)} mm - Netto benutting: {pct}%)"
            ))

        legend_x = total_sheets * (sheet_w_cm + sheet_gap_x)
        add_legend_to_sketch(
            root_comp, sketch_map, created_sketches, text_items, detected_depths,
            legend_x, total_sheets, sheet_w_cm, sheet_h_cm, spacing_cm
        )

        export_combined_dxf(sketch_map, text_items, dxf_path)

        for sk in reversed(created_sketches):
            if sk.isValid:
                sk.deleteMe()

        warn_msg = ""
        if oversized_warnings:
            warn_msg = "\n\nLET OP: Volgende onderdelen zijn groter dan de gekozen plaatmaat:\n- " + "\n- ".join(oversized_warnings)

        ui.messageBox(
            f'DXF succesvol aangemaakt!\n\n'
            f'Benodigd aantal platen ({clean_mm(sheet_w_cm*10)} x {clean_mm(sheet_h_cm*10)} mm): {total_sheets} plaat/platen\n'
            f'Bestand: {dxf_path}{warn_msg}',
            'Nesting & Export Voltooid'
        )

    except:
        for sk in reversed(created_sketches):
            try:
                if sk.isValid:
                    sk.deleteMe()
            except:
                pass
        ui.messageBox('Fout tijdens DXF-generatie:\n{}'.format(traceback.format_exc()))


def get_or_create_sketch(comp, sketch_map, created_sketches, layer_name):
    if layer_name in sketch_map:
        return sketch_map[layer_name]
    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = f"TEMP_CNC_{layer_name}"
    sketch_map[layer_name] = sk
    created_sketches.append(sk)
    return sk


def project_loop_edges_to_sketch(loop, sketch):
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


def add_legend_to_sketch(comp, sketch_map, created_sketches, text_items, detected_depths, x_pos, total_sheets, sheet_w, sheet_h, spacing):
    sk = get_or_create_sketch(comp, sketch_map, created_sketches, "INFO_EN_LEGENDE")
    lines = sk.sketchCurves.sketchLines

    y_cursor = sheet_h
    line_step = 2.0

    legend_lines = [
        "=== CNC FREESINSTRUCTIES & LEGENDE (HANSSENS HOUT) ===",
        f"PLAATOVERZICHT: {total_sheets} plaat/platen van {clean_mm(sheet_w*10)} x {clean_mm(sheet_h*10)} mm (tussenruimte {clean_mm(spacing*10)} mm)",
        "",
        "BELANGRIJK - ZICHTZIJDE & PLAATKWALITEIT:",
        "- De getekende bovenzijde (met alle groeven/pockets) is de NIET-ZICHTBARE kant.",
        "- De onderzijde (liggend op de CNC-tafel) is de ZICHTZIJDE en moet de BESTE KWALITEIT hout zijn.",
        "- Alle buitenmaten zijn netto afgewerkte maten in millimeters.",
        "",
        "LAGEN & FREESDIEPTES:"
    ]

    for layer_name, desc in sorted(detected_depths):
        legend_lines.append(f"- Laag [{layer_name}]: {desc}")

    legend_lines.append("- Laag [INFO_EN_LEGENDE]: Plaatkaders & tekst/info (NIET frezen).")

    for text_str in legend_lines:
        if text_str:
            text_items.append(("INFO_EN_LEGENDE", x_pos + 2.0, y_cursor, 0.9, text_str))
        y_cursor -= line_step

    p_tl = adsk.core.Point3D.create(x_pos + 1.0, sheet_h + 1.5, 0)
    p_tr = adsk.core.Point3D.create(x_pos + 145.0, sheet_h + 1.5, 0)
    p_br = adsk.core.Point3D.create(x_pos + 145.0, y_cursor - 0.5, 0)
    p_bl = adsk.core.Point3D.create(x_pos + 1.0, y_cursor - 0.5, 0)
    lines.addByTwoPoints(p_tl, p_tr)
    lines.addByTwoPoints(p_tr, p_br)
    lines.addByTwoPoints(p_br, p_bl)
    lines.addByTwoPoints(p_bl, p_tl)


def export_combined_dxf(sketch_map, text_items, dxf_path):
    layer_colors = {
        "INFO_EN_LEGENDE": 7,
    }
    available_colors = [3, 4, 5, 6, 2]
    color_idx = 0

    for lname in sketch_map.keys():
        if lname not in layer_colors:
            if "BUITENCONTOUR" in lname:
                layer_colors[lname] = 1
            elif "BINNEN_SLEUVEN" in lname:
                layer_colors[lname] = 5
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