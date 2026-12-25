% =============================================================================
% Proyecto 2 · Robotín · Servidor 1 MCP: Medicina
% Base de Conocimiento Clínica en SWI-Prolog (consultada desde Python vía janus)
%
% Toda la lógica de diagnóstico, signos de alarma, contraindicaciones,
% alergias (incluida reactividad cruzada), interacciones medicamentosas y
% alternativas terapéuticas vive aquí en Prolog.
% =============================================================================

:- module(medicina_kb, [
    evaluar_diagnosticos/7,
    evaluar_recomendacion/7,
    evaluar_interacciones/2,
    evaluar_alternativas/7,
    listar_enfermedades/1,
    ficha_medicamento/2,
    listar_signos_alarma/1
]).

:- use_module(library(lists)).

% =============================================================================
% 1. SINÓNIMOS Y NORMALIZACIÓN EN PROLOG
% =============================================================================

% Sinónimos de síntomas (clave normalizada -> síntoma canónico)
sinonimo_sintoma(cefalea, dolor_de_cabeza).
sinonimo_sintoma(dolor_cabeza, dolor_de_cabeza).
sinonimo_sintoma(jaqueca, dolor_de_cabeza).
sinonimo_sintoma(migrana, dolor_de_cabeza).
sinonimo_sintoma(fotofobia, sensibilidad_a_la_luz).
sinonimo_sintoma(molestia_luz, sensibilidad_a_la_luz).
sinonimo_sintoma(sensibilidad_luz, sensibilidad_a_la_luz).

sinonimo_sintoma(temperatura_alta, fiebre).
sinonimo_sintoma(calentura, fiebre).
sinonimo_sintoma(febricula, fiebre).
sinonimo_sintoma(malestar_general, dolor_de_cuerpo).
sinonimo_sintoma(dolor_muscular, dolor_de_cuerpo).
sinonimo_sintoma(dolor_cuerpo, dolor_de_cuerpo).
sinonimo_sintoma(cuerpo_cortado, dolor_de_cuerpo).
sinonimo_sintoma(congestion_nasal, congestion).
sinonimo_sintoma(nariz_tapada, congestion).
sinonimo_sintoma(moco, congestion).
sinonimo_sintoma(tos_seca, tos).
sinonimo_sintoma(tos_con_flema, tos).

sinonimo_sintoma(diarrea, evacuaciones_liquidas).
sinonimo_sintoma(heces_liquidas, evacuaciones_liquidas).
sinonimo_sintoma(estomago_flojo, evacuaciones_liquidas).
sinonimo_sintoma(sed_intensa, deshidratacion).

sinonimo_sintoma(ardor_estomago, ardor_de_estomago).
sinonimo_sintoma(dolor_boca_estomago, ardor_de_estomago).
sinonimo_sintoma(agruras, acidez).
sinonimo_sintoma(reflujo, acidez).
sinonimo_sintoma(nauseas, nausea).
sinonimo_sintoma(ganas_de_vomitar, nausea).

sinonimo_sintoma(dolor_garganta, dolor_de_garganta_intenso).
sinonimo_sintoma(dolor_de_garganta, dolor_de_garganta_intenso).
sinonimo_sintoma(garganta_inflamada, dolor_de_garganta_intenso).
sinonimo_sintoma(exudado_amigdalino, placas_blancas).
sinonimo_sintoma(puntos_blancos_garganta, placas_blancas).

sinonimo_sintoma(estornudo, estornudos).
sinonimo_sintoma(ojos_llorosos, picazon_de_ojos).
sinonimo_sintoma(picazon_ojos, picazon_de_ojos).
sinonimo_sintoma(comezon_ojos, picazon_de_ojos).
sinonimo_sintoma(rinitis, estornudos).

sinonimo_sintoma(mucha_sed, sed).
sinonimo_sintoma(polidipsia, sed).
sinonimo_sintoma(poliuria, orina_frecuente).
sinonimo_sintoma(hiperglucemia, glucosa_alta).
sinonimo_sintoma(azucar_alta, glucosa_alta).

% Síntomas de enfermedades ficticias (universo Marvel de la BD)
sinonimo_sintoma(piel_verde, piel_verdosa).
sinonimo_sintoma(enojo_extremo, irritabilidad).
sinonimo_sintoma(manchas_negras, manchas_negras_en_la_piel).
sinonimo_sintoma(simbionte, manchas_negras_en_la_piel).
sinonimo_sintoma(cansancio_vibranio, cansancio_traje_vibranio).
sinonimo_sintoma(cansancio_despues_de_usar_trajes_de_vibranio, cansancio_traje_vibranio).
sinonimo_sintoma(fatiga_vibranio, cansancio_traje_vibranio).
sinonimo_sintoma(vertigo, vertigo_multiversal).
sinonimo_sintoma(mareo, vertigo_multiversal).
sinonimo_sintoma(vertigo_y_nausea_despues_de_saltar_entre_universos, vertigo_multiversal).
sinonimo_sintoma(mareo_saltar_universos, vertigo_multiversal).
sinonimo_sintoma(piel_de_metal, piel_metalica).
sinonimo_sintoma(delirios_grandeza, delirios_de_grandeza).
sinonimo_sintoma(gobernar_el_mundo, deseo_de_gobernar_el_mundo).

% Sinónimos de signos de alarma
sinonimo_sintoma(falta_de_aire, dificultad_para_respirar).
sinonimo_sintoma(disnea, dificultad_para_respirar).
sinonimo_sintoma(ahogo, dificultad_para_respirar).
sinonimo_sintoma(no_puede_respirar, dificultad_para_respirar).
sinonimo_sintoma(dolor_pecho, dolor_en_el_pecho).
sinonimo_sintoma(opresion_pecho, dolor_en_el_pecho).
sinonimo_sintoma(desmayo, perdida_de_conciencia).
sinonimo_sintoma(sincope, perdida_de_conciencia).
sinonimo_sintoma(convulsion, convulsiones).
sinonimo_sintoma(hemorragia, sangrado_severo).
sinonimo_sintoma(sangrado_abundante, sangrado_severo).
sinonimo_sintoma(anafilaxia, reaccion_anafilactica).
sinonimo_sintoma(hinchazon_labios, hinchazon_garganta).
sinonimo_sintoma(edema_glotis, hinchazon_garganta).
sinonimo_sintoma(fiebre_alta_mayor_39, fiebre_mayor_39).
sinonimo_sintoma(fiebre_40, fiebre_mayor_39).
sinonimo_sintoma(fiebre_39_5, fiebre_mayor_39).
sinonimo_sintoma(fiebre_mas_de_3_dias, fiebre_persistente).
sinonimo_sintoma(sangre_heces, sangre_en_heces).
sinonimo_sintoma(confusion, confusion_mental).

normalizar_sintoma(S, Canonico) :-
    ( sinonimo_sintoma(S, Canonico) -> true ; Canonico = S ).

% Sinónimos de medicamentos / principios activos
sinonimo_medicamento(paracetamol, acetaminofen).
sinonimo_medicamento(tylenol, acetaminofen).
sinonimo_medicamento(panadol, acetaminofen).
sinonimo_medicamento(aas, acido_acetilsalicilico).
sinonimo_medicamento(advil, ibuprofeno).
sinonimo_medicamento(motrin, ibuprofeno).
sinonimo_medicamento(dextrometorfano, jarabe_para_la_tos).
sinonimo_medicamento(jarabe_tos, jarabe_para_la_tos).
sinonimo_medicamento(sales_de_rehidratacion, suero_oral).
sinonimo_medicamento(sales_rehidratacion, suero_oral).
sinonimo_medicamento(suero_de_rehidratacion, suero_oral).
sinonimo_medicamento(acido_ascorbico, vitamina_c).
sinonimo_medicamento(dimenhidrinato, multiversina).
sinonimo_medicamento(gammaglobulina_estabilizada, suero_antigamma).
sinonimo_medicamento(resonador_sonico_oral, simbiolax).
sinonimo_medicamento(antidoto_de_latveria, latverina).
sinonimo_medicamento(vibranium_c, vibranium_c).
sinonimo_medicamento(vibranio_c, vibranium_c).
sinonimo_medicamento(paracetamol_fenilefrina, antigripal).

normalizar_medicamento(M, Canonico) :-
    ( sinonimo_medicamento(M, Canonico) -> true ; Canonico = M ).

% Sinónimos de enfermedades
sinonimo_enfermedad(resfriado, gripe).
sinonimo_enfermedad(resfriado_comun, gripe).
sinonimo_enfermedad(influenza, gripe).
sinonimo_enfermedad(cefalea, dolor_de_cabeza).
sinonimo_enfermedad(dolor_cabeza, dolor_de_cabeza).
sinonimo_enfermedad(diarrea, diarrea_aguda).
sinonimo_enfermedad(gastroenteritis, diarrea_aguda).
sinonimo_enfermedad(gastroenteritis_aguda, diarrea_aguda).
sinonimo_enfermedad(acidez_estomacal, gastritis).
sinonimo_enfermedad(faringitis, faringitis_bacteriana).
sinonimo_enfermedad(amigdalitis, faringitis_bacteriana).
sinonimo_enfermedad(alergia, alergia_estacional).
sinonimo_enfermedad(rinitis_alergica, alergia_estacional).
sinonimo_enfermedad(diabetes, diabetes_tipo_2).
sinonimo_enfermedad(diabetes_2, diabetes_tipo_2).

normalizar_enfermedad(E, Canonico) :-
    ( sinonimo_enfermedad(E, Canonico) -> true ; Canonico = E ).

% Sinónimos de alergias / familias farmacológicas
sinonimo_alergia(penicilinas, penicilina).
sinonimo_alergia(betalactamicos, penicilina).
sinonimo_alergia(amoxicilina, penicilina).
sinonimo_alergia(ampicilina, penicilina).
sinonimo_alergia(aines, aine).
sinonimo_alergia(antiinflamatorios, aine).
sinonimo_alergia(aspirina, salicilatos).
sinonimo_alergia(acido_acetilsalicilico, salicilatos).
sinonimo_alergia(paracetamol, paracetamol).
sinonimo_alergia(acetaminofen, paracetamol).
sinonimo_alergia(ibuprofeno, ibuprofeno).

normalizar_alergia(A, Canonico) :-
    ( sinonimo_alergia(A, Canonico) -> true ; Canonico = A ).

% =============================================================================
% 2. SIGNOS DE ALARMA Y REFERENCIA OBLIGATORIA
% =============================================================================
% signo_alarma(Id, SintomaClave, Descripcion, ReferirA, Motivo)

signo_alarma(
    sa_disnea,
    dificultad_para_respirar,
    'Dificultad para respirar o sensación de ahogo',
    emergencias,
    'Riesgo inmediato de insuficiencia respiratoria o reacción alérgica grave.'
).
signo_alarma(
    sa_dolor_pecho,
    dolor_en_el_pecho,
    'Dolor u opresión en el pecho',
    emergencias,
    'Posible síndrome coronario agudo o emergencia cardiopulmonar.'
).
signo_alarma(
    sa_conciencia,
    perdida_de_conciencia,
    'Pérdida de conciencia o desmayo',
    emergencias,
    'Compromiso neurológico o hemodinámico agudo.'
).
signo_alarma(
    sa_convulsiones,
    convulsiones,
    'Convulsiones activas o recientes',
    emergencias,
    'Emergencia neurológica que requiere atención hospitalaria inmediata.'
).
signo_alarma(
    sa_anafilaxia,
    reaccion_anafilactica,
    'Reacción alérgica sistémica (anafilaxia)',
    emergencias,
    'Riesgo vital inmediato por choque anafiláctico.'
).
signo_alarma(
    sa_edema,
    hinchazon_garganta,
    'Hinchazón de labios, lengua o garganta',
    emergencias,
    'Riesgo inminente de obstrucción de la vía aérea.'
).
signo_alarma(
    sa_sangrado,
    sangrado_severo,
    'Sangrado abundante o incontrolable',
    emergencias,
    'Riesgo de choque hipovolémico.'
).
signo_alarma(
    sa_deshidratacion_severa,
    deshidratacion_severa,
    'Deshidratación severa (letargo, ausencia de orina, mareo extremo)',
    emergencias,
    'Requiere hidratación intravenosa urgente.'
).
signo_alarma(
    sa_confusion,
    confusion_mental,
    'Confusión mental aguda o desorientación súbita',
    emergencias,
    'Signo de alarma neurológico o metabólico grave.'
).
signo_alarma(
    sa_fiebre_alta,
    fiebre_mayor_39,
    'Fiebre mayor de 39 °C',
    medico,
    'Requiere evaluación médica prioritaria para descartar infección severa.'
).
signo_alarma(
    sa_fiebre_persistente,
    fiebre_persistente,
    'Fiebre persistente por más de 3 días',
    medico,
    'Requiere valoración médica para identificar foco infeccioso.'
).
signo_alarma(
    sa_sangre_heces,
    sangre_en_heces,
    'Presencia de sangre en las heces',
    medico,
    'Requiere evaluación médica y estudios diagnósticos.'
).
signo_alarma(
    sa_dolor_abdominal,
    dolor_abdominal_intenso,
    'Dolor abdominal intenso o rígido',
    medico,
    'Requiere descartar abdomen agudo antes de medicar.'
).

% Regla adicional: fiebre en embarazo o lactante menor de 1 año es signo de alarma
detectar_alarmas_contexto(SintomasNorm, Edad, Embarazo, Alarmas) :-
    findall(
        _{
            id: Id,
            sintoma: SintomaClave,
            descripcion: Desc,
            referir_a: Ref,
            motivo: Motivo
        },
        (
            member(S, SintomasNorm),
            signo_alarma(Id, S, Desc, Ref, Motivo),
            SintomaClave = S
        ),
        AlarmasDirectas
    ),
    ( (Embarazo == true, member(fiebre, SintomasNorm)) ->
        AlarmaEmb = [_{
            id: sa_fiebre_embarazo,
            sintoma: fiebre_en_embarazo,
            descripcion: 'Fiebre durante el embarazo',
            referir_a: medico,
            motivo: 'Toda fiebre en gestación requiere valoración obstétrica directa.'
        }]
    ; AlarmaEmb = []
    ),
    ( (Edad < 1, member(fiebre, SintomasNorm)) ->
        AlarmaLact = [_{
            id: sa_fiebre_lactante,
            sintoma: fiebre_en_lactante,
            descripcion: 'Fiebre en menor de 1 año',
            referir_a: emergencias,
            motivo: 'Los lactantes menores de 1 año con fiebre requieren evaluación médica urgente.'
        }]
    ; AlarmaLact = []
    ),
    append(AlarmasDirectas, AlarmaEmb, Tmp),
    append(Tmp, AlarmaLact, Alarmas).

% Determina el nivel máximo de referencia a partir de una lista de alarmas
nivel_referencia([], ninguna).
nivel_referencia(Alarmas, emergencias) :-
    member(A, Alarmas),
    A.referir_a == emergencias, !.
nivel_referencia([_|_], medico).

% =============================================================================
% 3. ENFERMEDADES (12 ENFERMEDADES DE LA FARMACIA: 7 COMUNES + 5 FICTICIAS)
% =============================================================================
% enfermedad(Id, Nombre, Origen, Gravedad, SintomasCriterio, CriteriosExclusion, Descripcion)

enfermedad(
    gripe,
    'Gripe',
    comun,
    moderada,
    [fiebre, dolor_de_cuerpo, congestion, tos],
    [placas_blancas, piel_verdosa, piel_metalica],
    'Infección respiratoria viral caracterizada por fiebre, malestar corporal, congestión nasal y tos.'
).
enfermedad(
    dolor_de_cabeza,
    'Dolor de cabeza',
    comun,
    leve,
    [dolor_de_cabeza, sensibilidad_a_la_luz],
    [perdida_de_conciencia, convulsiones, confusion_mental],
    'Cefalea tensional o migrañosa leve a moderada con posible fotofobia.'
).
enfermedad(
    diarrea_aguda,
    'Diarrea aguda',
    comun,
    moderada,
    [evacuaciones_liquidas, deshidratacion],
    [sangre_en_heces, deshidratacion_severa],
    'Cuadro gastrointestinal agudo con evacuaciones líquidas y riesgo de deshidratación.'
).
enfermedad(
    gastritis,
    'Gastritis',
    comun,
    leve,
    [ardor_de_estomago, acidez, nausea],
    [sangrado_severo, dolor_en_el_pecho],
    'Irritación de la mucosa gástrica manifestada por ardor epigástrico, acidez y náusea.'
).
enfermedad(
    faringitis_bacteriana,
    'Faringitis bacteriana',
    comun,
    moderada,
    [dolor_de_garganta_intenso, fiebre, placas_blancas],
    [dificultad_para_respirar, hinchazon_garganta],
    'Infección bacteriana faríngea con exudado blanquecino y fiebre; requiere confirmación y receta médica.'
).
enfermedad(
    alergia_estacional,
    'Alergia estacional',
    comun,
    leve,
    [estornudos, picazon_de_ojos, congestion],
    [fiebre, dificultad_para_respirar, reaccion_anafilactica],
    'Rinitis alérgica estacional sin fiebre, con estornudos, prurito ocular y congestión nasal.'
).
enfermedad(
    diabetes_tipo_2,
    'Diabetes tipo 2',
    comun,
    grave,
    [sed, orina_frecuente, glucosa_alta],
    [perdida_de_conciencia, confusion_mental],
    'Trastorno metabólico crónico con hiperglucemia; el manejo farmacológico requiere prescripción y control médico.'
).
enfermedad(
    fiebre_gamma,
    'Fiebre gamma',
    ficticia,
    grave,
    [piel_verdosa, irritabilidad, fuerza_descontrolada],
    [],
    'Alteración por radiación gamma (universo Marvel); requiere receta y firma del farmacéutico de turno.'
).
enfermedad(
    simbiosis_parasitaria,
    'Simbiosis parasitaria',
    ficticia,
    grave,
    [manchas_negras_en_la_piel, voz_doble, hambre_intensa],
    [],
    'Colonización por organismo simbionte (universo Marvel); requiere receta y firma del farmacéutico de turno.'
).
enfermedad(
    fatiga_de_vibranio,
    'Fatiga de vibranio',
    ficticia,
    leve,
    [cansancio_traje_vibranio],
    [],
    'Agotamiento leve tras exposición prolongada a trajes de vibranio (universo Marvel).'
).
enfermedad(
    mareo_multiversal,
    'Mareo multiversal',
    ficticia,
    leve,
    [vertigo_multiversal, nausea],
    [perdida_de_conciencia],
    'Vértigo y náusea transitorios posteriores a saltos entre universos (universo Marvel).'
).
enfermedad(
    fiebre_de_doom,
    'Fiebre de Doom',
    ficticia,
    grave,
    [piel_metalica, delirios_de_grandeza, deseo_de_gobernar_el_mundo],
    [],
    'Síndrome agudo latveriano (universo Marvel); requiere receta y firma del farmacéutico de turno.'
).

% =============================================================================
% 4. CATÁLOGO FARMACOLÓGICO EN PROLOG
% =============================================================================
% medicamento(
%   Id, NombreComercial, PrincipioActivo, Categoria, Presentacion,
%   DosisReferencia, RequiereReceta, EdadMinima, ContraindicadoEmbarazo,
%   GruposAlergia, EnfermedadesIndicadas, EnfermedadesContraindicadas
% )

medicamento(
    acetaminofen,
    'Acetaminofén',
    'paracetamol',
    'analgésico',
    'tabletas 500 mg x 24',
    'Adultos y >=12 años: 500 mg cada 6-8 horas (máx. 4 g/día). Niños 6-11 años: 10-15 mg/kg cada 6-8 h bajo supervisión.',
    false,
    6,
    false,
    [paracetamol, acetaminofen],
    [gripe, dolor_de_cabeza],
    []
).
medicamento(
    aspirina,
    'Aspirina',
    'ácido acetilsalicílico',
    'analgésico',
    'tabletas 500 mg x 20',
    'Adultos (>=16 años): 500 mg cada 6-8 horas con alimentos (máx. 3 g/día).',
    false,
    16,
    true,
    [salicilatos, aine, aspirina, acido_acetilsalicilico],
    [dolor_de_cabeza],
    [gastritis]
).
medicamento(
    acido_acetilsalicilico,
    'Ácido acetilsalicílico',
    'ácido acetilsalicílico',
    'analgésico',
    'tabletas 500 mg x 20',
    'Adultos (>=16 años): 500 mg cada 6-8 horas con alimentos (máx. 3 g/día).',
    false,
    16,
    true,
    [salicilatos, aine, aspirina, acido_acetilsalicilico],
    [dolor_de_cabeza],
    [gastritis]
).
medicamento(
    ibuprofeno,
    'Ibuprofeno',
    'ibuprofeno',
    'analgésico',
    'tabletas 400 mg x 20',
    'Adultos y >=12 años: 400 mg cada 8 horas con alimentos (máx. 1200 mg/día sin receta).',
    false,
    12,
    true,
    [aine, ibuprofeno],
    [dolor_de_cabeza, gripe],
    [gastritis]
).
medicamento(
    antigripal,
    'Antigripal',
    'paracetamol + fenilefrina',
    'antigripal',
    'sobres x 10',
    'Adultos y >=12 años: 1 sobre disuelto en agua tibia cada 6-8 horas (máx. 4 sobres/día).',
    false,
    12,
    true,
    [paracetamol, fenilefrina, antigripal],
    [gripe],
    []
).
medicamento(
    jarabe_para_la_tos,
    'Jarabe para la tos',
    'dextrometorfano',
    'antigripal',
    'frasco 120 ml',
    'Adultos y >=12 años: 10 ml cada 6-8 horas. Niños 6-11 años: 5 ml cada 6-8 horas.',
    false,
    6,
    true,
    [dextrometorfano, jarabe_para_la_tos],
    [gripe],
    []
).
medicamento(
    suero_oral,
    'Suero oral',
    'sales de rehidratación',
    'gastrointestinal',
    'sobre 1 L',
    'Disolver 1 sobre en 1 litro de agua segura; beber en pequeños sorbos tras cada evacuación líquida.',
    false,
    0,
    false,
    [],
    [diarrea_aguda],
    []
).
medicamento(
    omeprazol,
    'Omeprazol',
    'omeprazol',
    'gastrointestinal',
    'cápsulas 20 mg x 14',
    'Adultos y >=12 años: 20 mg una vez al día, 30 minutos antes del desayuno, hasta 14 días.',
    false,
    12,
    true,
    [inhibidores_bomba_protones, omeprazol],
    [gastritis],
    []
).
medicamento(
    amoxicilina,
    'Amoxicilina',
    'amoxicilina',
    'antibiótico',
    'cápsulas 500 mg x 21',
    'Según receta médica (referencia adultos: 500 mg cada 8 horas por 7 días). Requiere receta vigente.',
    true,
    1,
    false,
    [penicilina, betalactamicos, amoxicilina],
    [faringitis_bacteriana],
    []
).
medicamento(
    loratadina,
    'Loratadina',
    'loratadina',
    'antialérgico',
    'tabletas 10 mg x 10',
    'Adultos y >=6 años (>30 kg): 10 mg una vez al día.',
    false,
    6,
    false,
    [antihistaminicos, loratadina],
    [alergia_estacional],
    []
).
medicamento(
    metformina,
    'Metformina',
    'metformina',
    'crónicos',
    'tabletas 850 mg x 30',
    'Según receta médica (referencia: 850 mg con alimentos 1-2 veces al día). Requiere receta vigente.',
    true,
    10,
    true,
    [biguanidas, metformina],
    [diabetes_tipo_2],
    []
).
medicamento(
    vitamina_c,
    'Vitamina C',
    'ácido ascórbico',
    'vitaminas',
    'tabletas efervescentes x 10',
    'Adultos y >=12 años: 1 tableta efervescente al día disuelta en agua.',
    false,
    4,
    false,
    [acido_ascorbico],
    [gripe, fatiga_de_vibranio],
    []
).
medicamento(
    suero_antigamma,
    'Suero Antigamma',
    'gammaglobulina estabilizada',
    'especialidades',
    'ampolla 10 ml',
    'Según receta médica y firma del farmacéutico de turno: 1 ampolla de 10 ml dosis única supervisada.',
    true,
    18,
    true,
    [gammaglobulina, suero_antigamma],
    [fiebre_gamma],
    []
).
medicamento(
    simbiolax,
    'Simbiolax',
    'resonador sónico oral',
    'especialidades',
    'cápsulas x 10',
    'Según receta médica y firma del farmacéutico de turno: 1 cápsula cada 12 horas por 5 días.',
    true,
    18,
    true,
    [resonadores_sonicos, simbiolax],
    [simbiosis_parasitaria],
    []
).
medicamento(
    vibranium_c,
    'Vibranium-C',
    'ácido ascórbico + vibranio',
    'vitaminas',
    'tabletas efervescentes x 10',
    'Adultos y >=12 años: 1 tableta efervescente al día tras uso de traje de vibranio.',
    false,
    12,
    true,
    [vibranio, vibranium_c],
    [fatiga_de_vibranio],
    []
).
medicamento(
    multiversina,
    'Multiversina',
    'dimenhidrinato',
    'gastrointestinal',
    'tabletas 50 mg x 12',
    'Adultos y >=12 años: 50 mg cada 6-8 horas (máx. 400 mg/día). Niños 6-11 años: 25 mg cada 6-8 horas.',
    false,
    6,
    true,
    [antihistaminicos, dimenhidrinato, multiversina],
    [mareo_multiversal],
    []
).
medicamento(
    latverina,
    'Latverina',
    'antídoto de Latveria',
    'especialidades',
    'tabletas x 7',
    'Según receta médica y firma del farmacéutico de turno: 1 tableta diaria por 7 días.',
    true,
    18,
    true,
    [compuestos_latverianos, latverina],
    [fiebre_de_doom],
    []
).

% =============================================================================
% 5. INTERACCIONES MEDICAMENTOSAS
% =============================================================================
% interaccion_base(Med1, Med2, Gravedad, Explicacion)

interaccion_base(
    acetaminofen, antigripal, grave,
    'Duplicidad terapéutica de paracetamol: riesgo elevado de hepatotoxicidad por sobredosis.'
).
interaccion_base(
    aspirina, ibuprofeno, moderada,
    'Aumenta el riesgo de irritación y sangrado gastrointestinal; el ibuprofeno puede reducir el efecto antiagregante de la aspirina.'
).
interaccion_base(
    acido_acetilsalicilico, ibuprofeno, moderada,
    'Aumenta el riesgo de irritación y sangrado gastrointestinal; uso concomitante de dos AINEs no recomendado.'
).
interaccion_base(
    aspirina, acido_acetilsalicilico, grave,
    'Duplicidad del mismo principio activo (ácido acetilsalicílico): riesgo de toxicidad por salicilatos y hemorragia gástrica.'
).
interaccion_base(
    aspirina, warfarina, grave,
    'Potenciación del efecto anticoagulante con riesgo grave de hemorragia.'
).
interaccion_base(
    acido_acetilsalicilico, warfarina, grave,
    'Potenciación del efecto anticoagulante con riesgo grave de hemorragia.'
).
interaccion_base(
    ibuprofeno, warfarina, grave,
    'Aumento severo del riesgo de sangrado gastrointestinal y sistémico.'
).
interaccion_base(
    acetaminofen, warfarina, moderada,
    'El uso prolongado o en dosis altas de paracetamol puede elevar el INR y el riesgo de sangrado.'
).
interaccion_base(
    ibuprofeno, enalapril, moderada,
    'Los AINEs disminuyen el efecto antihipertensivo de los IECA y aumentan el riesgo de lesión renal.'
).
interaccion_base(
    ibuprofeno, losartan, moderada,
    'Los AINEs reducen el efecto antihipertensivo de los ARA-II y pueden afectar la función renal.'
).
interaccion_base(
    amoxicilina, metotrexato, grave,
    'Disminuye la eliminación renal de metotrexato aumentando su toxicidad hematológica y hepática.'
).
interaccion_base(
    amoxicilina, warfarina, moderada,
    'Puede potenciar el efecto anticoagulante de la warfarina; requiere vigilancia de INR.'
).
interaccion_base(
    omeprazol, clopidogrel, grave,
    'Inhibe CYP2C19 y reduce significativamente la activación antiplaquetaria de clopidogrel.'
).
interaccion_base(
    metformina, alcohol, grave,
    'Incrementa el riesgo de acidosis láctica e hipoglucemia.'
).
interaccion_base(
    jarabe_para_la_tos, fluoxetina, grave,
    'Riesgo de síndrome serotoninérgico por interacción entre dextrometorfano e ISRS.'
).
interaccion_base(
    jarabe_para_la_tos, sertralina, grave,
    'Riesgo de síndrome serotoninérgico por interacción entre dextrometorfano e ISRS.'
).
interaccion_base(
    jarabe_para_la_tos, multiversina, moderada,
    'Efecto aditivo depresor del sistema nervioso central (somnolencia y sedación).'
).
interaccion_base(
    loratadina, multiversina, leve,
    'Duplicidad de antihistamínicos que puede incrementar la somnolencia.'
).
interaccion_base(
    suero_antigamma, simbiolax, grave,
    'Interferencia bioenergética severa entre gammaglobulina estabilizada y resonador sónico.'
).
interaccion_base(
    latverina, vibranium_c, moderada,
    'Las trazas de vibranio pueden reducir la eficacia del antídoto de Latveria.'
).

interaccion_simetrica(M1, M2, Gravedad, Explicacion) :-
    interaccion_base(M1, M2, Gravedad, Explicacion).
interaccion_simetrica(M1, M2, Gravedad, Explicacion) :-
    interaccion_base(M2, M1, Gravedad, Explicacion).

% =============================================================================
% 6. EQUIVALENCIAS Y ALTERNATIVAS TERAPÉUTICAS
% =============================================================================
% equivalencia_base(Med1, Med2, Tipo)

equivalencia_base(aspirina, acido_acetilsalicilico, mismo_principio_activo).
equivalencia_base(aspirina, acetaminofen, alternativa_terapeutica).
equivalencia_base(aspirina, ibuprofeno, alternativa_terapeutica).
equivalencia_base(acido_acetilsalicilico, acetaminofen, alternativa_terapeutica).
equivalencia_base(acido_acetilsalicilico, ibuprofeno, alternativa_terapeutica).
equivalencia_base(acetaminofen, ibuprofeno, alternativa_terapeutica).
equivalencia_base(antigripal, acetaminofen, alternativa_terapeutica).
equivalencia_base(antigripal, jarabe_para_la_tos, alternativa_terapeutica).
equivalencia_base(antigripal, ibuprofeno, alternativa_terapeutica).
equivalencia_base(jarabe_para_la_tos, antigripal, alternativa_terapeutica).
equivalencia_base(vitamina_c, vibranium_c, alternativa_terapeutica).

equivalencia_simetrica(M1, M2, Tipo) :-
    equivalencia_base(M1, M2, Tipo).
equivalencia_simetrica(M1, M2, Tipo) :-
    equivalencia_base(M2, M1, Tipo).

% =============================================================================
% 7. MOTOR DE INFERENCIA: DIAGNÓSTICO
% =============================================================================

interseccion([], _, []).
interseccion([H|T], Lista, [H|Resto]) :-
    member(H, Lista), !,
    interseccion(T, Lista, Resto).
interseccion([_|T], Lista, Resto) :-
    interseccion(T, Lista, Resto).

clasificar_probabilidad(Ratio, alta) :- Ratio >= 0.65, !.
clasificar_probabilidad(Ratio, media) :- Ratio >= 0.35, !.
clasificar_probabilidad(_, baja).

evaluar_una_enfermedad(SintomasNorm, Diag) :-
    enfermedad(Id, Nombre, Origen, Gravedad, Criterios, Exclusiones, Desc),
    interseccion(Criterios, SintomasNorm, Cumplidos),
    Cumplidos \= [],
    interseccion(Exclusiones, SintomasNorm, Excluidos),
    Excluidos == [],
    length(Cumplidos, NCumplidos),
    length(Criterios, NTotal),
    Ratio is NCumplidos / NTotal,
    ScorePct is round(Ratio * 100),
    clasificar_probabilidad(Ratio, NivelProb),
    format(atom(Justificacion),
        'Cumple ~w de ~w criterios diagnósticos (~w) sin criterios de exclusión presentes.',
        [NCumplidos, NTotal, Cumplidos]),
    Diag = _{
        enfermedad_id: Id,
        nombre: Nombre,
        origen: Origen,
        gravedad: Gravedad,
        probabilidad: NivelProb,
        puntaje_pct: ScorePct,
        criterios_cumplidos: Cumplidos,
        criterios_totales: Criterios,
        justificacion_logica: Justificacion,
        descripcion: Desc
    }.

ordenar_por_puntaje(Diags, Ordenados) :-
    map_list_to_pairs(puntaje_negativo, Diags, Pares),
    keysort(Pares, ParesOrd),
    pairs_values(ParesOrd, Ordenados).

puntaje_negativo(Dict, Neg) :-
    Neg is -Dict.puntaje_pct.

% evaluar_diagnosticos(+Sintomas, +Edad, +PesoKg, +Embarazo, +Alergias, +MedsActuales, -Resultado)
evaluar_diagnosticos(SintomasIn, Edad, PesoKg, Embarazo, AlergiasIn, MedsActualesIn, Resultado) :-
    maplist(normalizar_sintoma, SintomasIn, SintomasRaw),
    sort(SintomasRaw, SintomasNorm),
    detectar_alarmas_contexto(SintomasNorm, Edad, Embarazo, Alarmas),
    nivel_referencia(Alarmas, RefAlarma),
    findall(D, evaluar_una_enfermedad(SintomasNorm, D), DiagsRaw),
    ordenar_por_puntaje(DiagsRaw, Diags),
    % Si algún diagnóstico compatible es grave y no había emergencia, sugerir médico
    ( RefAlarma \== ninguna ->
        ReferirA = RefAlarma
    ; ( member(DGrave, Diags), DGrave.gravedad == grave ) ->
        ReferirA = medico
    ; ReferirA = ninguna
    ),
    ( ReferirA == emergencias ->
        DebeReferir = true,
        AvisoRef = 'ATENCIÓN: Se detectaron signos de alarma de emergencia. Referir inmediatamente a sala de emergencias antes de cualquier medicación.'
    ; ReferirA == medico ->
        DebeReferir = true,
        AvisoRef = 'ATENCIÓN: Se detectaron signos de alarma o patología grave. Referir a valoración médica.'
    ; DebeReferir = false,
      AvisoRef = 'No se detectaron signos de alarma inmediatos.'
    ),
    Resultado = _{
        sintomas_evaluados: SintomasNorm,
        datos_paciente: _{
            edad: Edad,
            peso_kg: PesoKg,
            embarazo: Embarazo,
            alergias: AlergiasIn,
            medicamentos_actuales: MedsActualesIn
        },
        diagnosticos: Diags,
        signos_alarma: Alarmas,
        debe_referir: DebeReferir,
        referir_a: ReferirA,
        mensaje_referencia: AvisoRef
    }.

% =============================================================================
% 8. MOTOR DE INFERENCIA: CONTRAINDICACIONES Y RECOMENDACIÓN
% =============================================================================

% Evalúa todos los motivos de descarte para un medicamento dado un paciente
motivos_descarte(MedId, DiagCanonico, Edad, Embarazo, AlergiasNorm, MedsNorm, Motivos) :-
    medicamento(MedId, _, _, _, _, _, _, EdadMin, ContraEmb, GruposAlergia, _, EnfsContra),
    % 1. Contraindicación por edad
    ( Edad < EdadMin ->
        format(atom(MotEdad), 'Edad del paciente (~w años) menor a la edad mínima segura (~w años).', [Edad, EdadMin]),
        M1 = [_{tipo: edad, detalle: MotEdad}]
    ; M1 = []
    ),
    % 2. Contraindicación por embarazo
    ( (Embarazo == true, ContraEmb == true) ->
        M2 = [_{tipo: contraindicacion, detalle: 'Contraindicado durante el embarazo.'}]
    ; M2 = []
    ),
    % 3. Contraindicación por alergia directa o de grupo farmacológico
    findall(
        _{tipo: alergia, detalle: DetAl},
        (
            member(Al, AlergiasNorm),
            ( Al == MedId ; member(Al, GruposAlergia) ),
            format(atom(DetAl), 'Alergia declarada (~w) con riesgo de reacción o reactividad cruzada.', [Al])
        ),
        M3Raw
    ),
    sort(M3Raw, M3),
    % 4. Contraindicación por enfermedad actual
    ( (DiagCanonico \== ninguno, member(DiagCanonico, EnfsContra)) ->
        format(atom(DetEnf), 'Contraindicado en pacientes con ~w.', [DiagCanonico]),
        M4 = [_{tipo: contraindicacion, detalle: DetEnf}]
    ; M4 = []
    ),
    % 5. Interacción medicamentosa grave o moderada con medicamentos actuales
    findall(
        _{tipo: interaccion, detalle: DetInt},
        (
            member(MedAct, MedsNorm),
            interaccion_simetrica(MedId, MedAct, Grav, Exp),
            ( Grav == grave ; Grav == moderada ),
            format(atom(DetInt), 'Interacción ~w con ~w: ~w', [Grav, MedAct, Exp])
        ),
        M5Raw
    ),
    sort(M5Raw, M5),
    append([M1, M2, M3, M4, M5], Motivos).

% Verifica si el diagnóstico indicado corresponde a un signo de alarma
diagnostico_es_alarma(DiagNorm, AlarmaDict) :-
    normalizar_sintoma(DiagNorm, SintCanon),
    signo_alarma(Id, SintCanon, Desc, Ref, Motivo),
    AlarmaDict = _{
        id: Id,
        sintoma: SintCanon,
        descripcion: Desc,
        referir_a: Ref,
        motivo: Motivo
    }.

dosis_con_peso(acetaminofen, Edad, PesoKg, DosisBase, DosisFinal) :-
    Edad < 12, !,
    DosisMin is round(PesoKg * 10),
    DosisMax is round(PesoKg * 15),
    format(atom(DosisFinal),
        '~w Cálculo orientativo pediátrico para ~w kg: ~w-~w mg por toma cada 6-8 h (validar presentación pediátrica).',
        [DosisBase, PesoKg, DosisMin, DosisMax]).
dosis_con_peso(_, _, _, DosisBase, DosisBase).

% evaluar_recomendacion(+Diagnostico, +Edad, +PesoKg, +Embarazo, +Alergias, +MedsActuales, -Resultado)
evaluar_recomendacion(DiagIn, Edad, PesoKg, Embarazo, AlergiasIn, MedsActualesIn, Resultado) :-
    ( diagnostico_es_alarma(DiagIn, Alarma) ->
        Resultado = _{
            diagnostico_evaluado: DiagIn,
            encontrado: true,
            debe_referir: true,
            referir_a: Alarma.referir_a,
            signos_alarma: [Alarma],
            medicamentos_seguros: [],
            medicamentos_descartados: [],
            mensaje: 'Se detectó un signo de alarma. No se recomienda medicación de mostrador; referir de inmediato.'
        }
    ; normalizar_enfermedad(DiagIn, DiagCanon),
      ( enfermedad(DiagCanon, NombreEnf, _, Gravedad, _, _, _) ->
            maplist(normalizar_alergia, AlergiasIn, AlergiasNorm0),
            append(AlergiasIn, AlergiasNorm0, AlergiasComb),
            sort(AlergiasComb, AlergiasNorm),
            maplist(normalizar_medicamento, MedsActualesIn, MedsNorm0),
            sort(MedsNorm0, MedsNorm),
            findall(MedId,
                ( medicamento(MedId, _, _, _, _, _, _, _, _, _, Indicaciones, _),
                  member(DiagCanon, Indicaciones) ),
                Candidatos
            ),
            clasificar_candidatos(Candidatos, DiagCanon, Edad, PesoKg, Embarazo, AlergiasNorm, MedsNorm, Seguros, Descartados),
            ( (Gravedad == grave ; Seguros == []) ->
                DebeRef = true,
                RefA = medico
            ; DebeRef = false,
              RefA = ninguna
            ),
            ( Seguros == [] ->
                Msg = 'No hay medicamentos seguros disponibles para este perfil de paciente; referir a un médico.'
            ; Gravedad == grave ->
                Msg = 'Patología grave: los medicamentos listados requieren receta médica y valoración profesional.'
            ; Msg = 'Medicamentos evaluados según reglas de seguridad clínica en Prolog.'
            ),
            Resultado = _{
                diagnostico_evaluado: NombreEnf,
                diagnostico_id: DiagCanon,
                gravedad: Gravedad,
                encontrado: true,
                debe_referir: DebeRef,
                referir_a: RefA,
                signos_alarma: [],
                medicamentos_seguros: Seguros,
                medicamentos_descartados: Descartados,
                mensaje: Msg
            }
      ; Resultado = _{
            diagnostico_evaluado: DiagIn,
            encontrado: false,
            debe_referir: true,
            referir_a: medico,
            signos_alarma: [],
            medicamentos_seguros: [],
            medicamentos_descartados: [],
            mensaje: 'Diagnóstico no encontrado en la base de conocimiento. Consultar recurso medicina://enfermedades o referir a médico.'
        }
      )
    ).

clasificar_candidatos([], _, _, _, _, _, _, [], []).
clasificar_candidatos([MedId|Resto], DiagCanon, Edad, PesoKg, Embarazo, AlergiasNorm, MedsNorm, Seguros, Descartados) :-
    medicamento(MedId, Nombre, Principio, Categoria, Presentacion, DosisBase, ReqReceta, _, _, _, _, _),
    motivos_descarte(MedId, DiagCanon, Edad, Embarazo, AlergiasNorm, MedsNorm, Motivos),
    ( Motivos == [] ->
        dosis_con_peso(MedId, Edad, PesoKg, DosisBase, DosisRef),
        Item = _{
            medicamento_id: MedId,
            nombre: Nombre,
            principio_activo: Principio,
            categoria: Categoria,
            presentacion: Presentacion,
            dosis_referencia: DosisRef,
            requiere_receta: ReqReceta
        },
        Seguros = [Item|SegResto],
        Descartados = DescResto
    ; ItemDesc = _{
            medicamento_id: MedId,
            nombre: Nombre,
            principio_activo: Principio,
            motivos_descarte: Motivos
        },
        Seguros = SegResto,
        Descartados = [ItemDesc|DescResto]
    ),
    clasificar_candidatos(Resto, DiagCanon, Edad, PesoKg, Embarazo, AlergiasNorm, MedsNorm, SegResto, DescResto).

% =============================================================================
% 9. MOTOR DE INFERENCIA: VERIFICACIÓN DE INTERACCIONES
% =============================================================================

pares_unicos([], []).
pares_unicos([H|T], Pares) :-
    findall(H-X, member(X, T), ParesH),
    pares_unicos(T, ParesT),
    append(ParesH, ParesT, Pares).

nombre_display_med(MedId, Nombre) :-
    medicamento(MedId, Nombre, _, _, _, _, _, _, _, _, _, _), !.
nombre_display_med(MedId, MedId).

evaluar_interacciones(MedsIn, Resultado) :-
    maplist(normalizar_medicamento, MedsIn, MedsNorm0),
    sort(MedsNorm0, MedsNorm),
    pares_unicos(MedsNorm, Pares),
    findall(
        _{
            medicamento_a: NombreA,
            medicamento_b: NombreB,
            gravedad: Grav,
            explicacion: Exp
        },
        (
            member(A-B, Pares),
            interaccion_simetrica(A, B, Grav, Exp),
            nombre_display_med(A, NombreA),
            nombre_display_med(B, NombreB)
        ),
        Interacciones
    ),
    ( Interacciones == [] ->
        HayInt = false,
        Resumen = 'No se detectaron interacciones registradas entre los medicamentos indicados.'
    ; HayInt = true,
      length(Interacciones, N),
      format(atom(Resumen), 'Se detectaron ~w interacción(es) medicamentosa(s).', [N])
    ),
    Resultado = _{
        medicamentos_evaluados: MedsNorm,
        hay_interacciones: HayInt,
        interacciones: Interacciones,
        resumen: Resumen
    }.

% =============================================================================
% 10. MOTOR DE INFERENCIA: ALTERNATIVAS TERAPÉUTICAS SEGURAS
% =============================================================================

evaluar_alternativas(MedIn, Edad, PesoKg, Embarazo, AlergiasIn, MedsActualesIn, Resultado) :-
    normalizar_medicamento(MedIn, MedCanon),
    ( medicamento(MedCanon, NombreOrig, PrincipioOrig, CategoriaOrig, _, _, _, _, _, _, IndicOrig, _) ->
        maplist(normalizar_alergia, AlergiasIn, AlergiasNorm0),
        append(AlergiasIn, AlergiasNorm0, AlergiasComb),
        sort(AlergiasComb, AlergiasNorm),
        maplist(normalizar_medicamento, MedsActualesIn, MedsNorm0),
        sort(MedsNorm0, MedsNorm),
        % Buscar equivalencias directas + otros medicamentos con misma indicación
        findall(AltId-TipoEq,
            (
                ( equivalencia_simetrica(MedCanon, AltId, TipoEq)
                ; ( medicamento(AltId, _, _, _, _, _, _, _, _, _, IndicAlt, _),
                    AltId \== MedCanon,
                    member(Ind, IndicOrig),
                    member(Ind, IndicAlt),
                    TipoEq = misma_indicacion
                  )
                ),
                AltId \== MedCanon
            ),
            AltsRaw
        ),
        deduplicar_alternativas(AltsRaw, [], AltsUnicas),
        filtrar_alternativas_seguras(AltsUnicas, Edad, PesoKg, Embarazo, AlergiasNorm, MedsNorm, Seguras, Descartadas),
        Resultado = _{
            medicamento_original: NombreOrig,
            medicamento_id: MedCanon,
            principio_activo: PrincipioOrig,
            categoria: CategoriaOrig,
            encontrado: true,
            alternativas_seguras: Seguras,
            alternativas_descartadas: Descartadas
        }
    ; Resultado = _{
        medicamento_original: MedIn,
        encontrado: false,
        alternativas_seguras: [],
        alternativas_descartadas: [],
        mensaje: 'Medicamento no encontrado en la base de conocimiento.'
      }
    ).

deduplicar_alternativas([], _, []).
deduplicar_alternativas([Id-Tipo|T], Vistos, Res) :-
    member(Id, Vistos), !,
    deduplicar_alternativas(T, Vistos, Res).
deduplicar_alternativas([Id-Tipo|T], Vistos, [Id-Tipo|Res]) :-
    deduplicar_alternativas(T, [Id|Vistos], Res).

filtrar_alternativas_seguras([], _, _, _, _, _, [], []).
filtrar_alternativas_seguras([AltId-TipoEq|Resto], Edad, PesoKg, Embarazo, AlergiasNorm, MedsNorm, Seguras, Descartadas) :-
    medicamento(AltId, Nombre, Principio, Categoria, Presentacion, DosisBase, ReqReceta, _, _, _, _, _),
    motivos_descarte(AltId, ninguno, Edad, Embarazo, AlergiasNorm, MedsNorm, Motivos),
    ( Motivos == [] ->
        dosis_con_peso(AltId, Edad, PesoKg, DosisBase, DosisRef),
        Item = _{
            medicamento_id: AltId,
            nombre: Nombre,
            principio_activo: Principio,
            categoria: Categoria,
            presentacion: Presentacion,
            tipo_equivalencia: TipoEq,
            dosis_referencia: DosisRef,
            requiere_receta: ReqReceta
        },
        Seguras = [Item|SegResto],
        Descartadas = DescResto
    ; ItemDesc = _{
            medicamento_id: AltId,
            nombre: Nombre,
            principio_activo: Principio,
            tipo_equivalencia: TipoEq,
            motivos_descarte: Motivos
        },
        Seguras = SegResto,
        Descartadas = [ItemDesc|DescResto]
    ),
    filtrar_alternativas_seguras(Resto, Edad, PesoKg, Embarazo, AlergiasNorm, MedsNorm, SegResto, DescResto).

% =============================================================================
% 11. CONSULTAS PARA RECURSOS MCP (RESOURCES)
% =============================================================================

listar_enfermedades(Lista) :-
    findall(
        _{
            id: Id,
            nombre: Nombre,
            origen: Origen,
            gravedad: Gravedad,
            criterios_diagnostico: Criterios,
            criterios_exclusion: Exclusiones,
            descripcion: Desc
        },
        enfermedad(Id, Nombre, Origen, Gravedad, Criterios, Exclusiones, Desc),
        Lista
    ).

ficha_medicamento(ClaveIn, Resultado) :-
    normalizar_medicamento(ClaveIn, MedCanon),
    ( medicamento(MedCanon, Nombre, Principio, Categoria, Presentacion, Dosis, ReqReceta, EdadMin, ContraEmb, GruposAl, Indic, EnfsContra) ->
        findall(
            _{con: OtroNombre, gravedad: Grav, explicacion: Exp},
            (
                interaccion_simetrica(MedCanon, Otro, Grav, Exp),
                nombre_display_med(Otro, OtroNombre)
            ),
            Interacciones
        ),
        Resultado = _{
            encontrado: true,
            medicamento_id: MedCanon,
            nombre: Nombre,
            principio_activo: Principio,
            categoria: Categoria,
            presentacion: Presentacion,
            indicaciones: Indic,
            contraindicaciones: _{
                edad_minima: EdadMin,
                contraindicado_embarazo: ContraEmb,
                grupos_alergia: GruposAl,
                enfermedades_contraindicadas: EnfsContra
            },
            interacciones: Interacciones,
            dosis_referencia: Dosis,
            requiere_receta: ReqReceta
        }
    ; Resultado = _{
        encontrado: false,
        consulta: ClaveIn,
        mensaje: 'No se encontró ficha para el medicamento o principio activo solicitado.'
      }
    ).

listar_signos_alarma(Lista) :-
    findall(
        _{
            id: Id,
            sintoma: Sintoma,
            descripcion: Desc,
            referir_a: Ref,
            motivo: Motivo
        },
        signo_alarma(Id, Sintoma, Desc, Ref, Motivo),
        Lista
    ).
