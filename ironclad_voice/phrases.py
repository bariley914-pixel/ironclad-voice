"""Built-in bilingual emergency content. Works with no models and no library.

These are short, standard lay first-aid reminders (in the style of Red Cross / AHA
public guidance). They are unreviewed drafts, not medical training or advice; a qualified person
should review them before anyone relies on them. Serious cards tell you to call 911 first.
"""
from .lang import norm

# Set phrases a responder can say to a Spanish (or English) speaker.
# keys: words that identify the phrase when you ask for it by voice ("ask where it hurts").
PHRASES = [
    {"id": "hurt", "en": "Are you hurt?", "es": "¿Está herido?", "keys": ["are you hurt", "esta herido", "is he hurt", "injured", "lastimado"]},
    {"id": "where", "en": "Where does it hurt?", "es": "¿Dónde le duele?", "keys": ["where does it hurt", "where it hurts", "donde le duele", "donde duele"]},
    {"id": "pain", "en": "From 1 to 10, how bad is the pain?", "es": "Del 1 al 10, ¿cuánto le duele?", "keys": ["how bad", "pain scale", "one to ten", "1 to 10", "cuanto le duele", "del 1 al 10"]},
    {"id": "breathe", "en": "Can you breathe?", "es": "¿Puede respirar?", "keys": ["can you breathe", "breathing", "puede respirar", "respira"]},
    {"id": "move", "en": "Don't move.", "es": "No se mueva.", "keys": ["dont move", "don t move", "do not move", "stay still", "no se mueva", "quieto"]},
    {"id": "calm", "en": "Stay calm. I'm here to help.", "es": "Mantenga la calma. Estoy aquí para ayudarle.", "keys": ["stay calm", "calm down", "here to help", "calma", "estoy aqui"]},
    {"id": "coming", "en": "Help is on the way.", "es": "La ayuda ya viene en camino.", "keys": ["help is coming", "on the way", "ambulance coming", "ya viene", "en camino"]},
    {"id": "name", "en": "What is your name?", "es": "¿Cómo se llama?", "keys": ["your name", "what is your name", "como se llama", "su nombre"]},
    {"id": "understand", "en": "Do you understand me?", "es": "¿Me entiende?", "keys": ["understand", "me entiende"]},
    {"id": "nod", "en": "Answer yes or no by nodding your head.", "es": "Responda sí o no con la cabeza.", "keys": ["nod", "yes or no", "si o no", "con la cabeza"]},
    {"id": "point", "en": "Point with one finger to where it hurts.", "es": "Señale con un dedo dónde le duele.", "keys": ["point", "show me", "senale", "con un dedo"]},
    {"id": "squeeze", "en": "Squeeze my hand.", "es": "Apriete mi mano.", "keys": ["squeeze", "my hand", "apriete", "mi mano"]},
    {"id": "head", "en": "Did you hit your head?", "es": "¿Se golpeó la cabeza?", "keys": ["hit your head", "hit his head", "golpeo la cabeza", "golpe en la cabeza"]},
    {"id": "faint", "en": "Did you pass out?", "es": "¿Perdió el conocimiento?", "keys": ["pass out", "passed out", "lose consciousness", "black out", "perdio el conocimiento", "se desmayo"]},
    {"id": "chest", "en": "Do you have chest pain?", "es": "¿Tiene dolor en el pecho?", "keys": ["chest pain", "dolor en el pecho", "dolor de pecho"]},
    {"id": "allergy", "en": "Are you allergic to any medicine?", "es": "¿Es alérgico a algún medicamento?", "keys": ["allergic", "allergy", "alergico", "alergia"]},
    {"id": "meds", "en": "Do you take any medicine?", "es": "¿Toma algún medicamento?", "keys": ["take any medicine", "medication", "medicine", "toma algun medicamento", "medicamentos"]},
    {"id": "diabetic", "en": "Are you diabetic?", "es": "¿Es diabético?", "keys": ["diabetic", "diabetes", "diabetico", "azucar"]},
    {"id": "pregnant", "en": "Are you pregnant?", "es": "¿Está embarazada?", "keys": ["pregnant", "embarazada"]},
    {"id": "others", "en": "Is anyone else hurt?", "es": "¿Hay alguien más herido?", "keys": ["anyone else", "someone else", "alguien mas", "otros heridos"]},
    {"id": "call", "en": "Call 911.", "es": "Llame al 911.", "keys": ["call 911", "call nine one one", "llame al 911", "llame al nueve uno uno"]},
    {"id": "touch", "en": "I am going to touch you to help.", "es": "Voy a tocarle para ayudarle.", "keys": ["touch you", "going to touch", "tocarle", "voy a tocar"]},
]

# First-aid cards. keys are accent-free stems; a card matches when a word starts with a key
# (single words) or the phrase appears (multi-word keys).
FIRST_AID = [
    {"id": "cpr", "title": {"en": "Not breathing - CPR", "es": "No respira - RCP"},
     "keys": ["not breathing", "no breathing", "no pulse", "cardiac", "cpr", "unresponsive", "collapsed",
              "no respira", "rcp", "paro", "inconsciente", "se desplomo", "sin pulso"],
     "en": ["Call 911 now, and send someone for an AED if one is nearby.",
            "Tap and shout. If there is no response and no normal breathing, start CPR.",
            "Heel of one hand on the center of the chest, other hand on top, arms straight. Push 2 inches (5 cm) deep, 100 to 120 times a minute.",
            "Let the chest come all the way up between pushes. Do not stop pushing.",
            "Turn on the AED as soon as it arrives and follow its voice prompts.",
            "Switch with another rescuer every 2 minutes if you can. Keep going until help takes over or they breathe normally."],
     "es": ["Llame al 911 ahora y pida un desfibrilador (DEA) si hay uno cerca.",
            "Sacúdalo y grite. Si no responde y no respira normal, empiece RCP.",
            "Talón de una mano en el centro del pecho, la otra encima, brazos rectos. Empuje 5 cm (2 pulgadas), 100 a 120 veces por minuto.",
            "Deje que el pecho vuelva a subir del todo entre cada compresión. No pare de empujar.",
            "Encienda el DEA en cuanto llegue y siga sus instrucciones de voz.",
            "Si puede, cambie con otra persona cada 2 minutos. Siga hasta que llegue ayuda o respire normal."]},
    {"id": "bleeding", "title": {"en": "Heavy bleeding", "es": "Sangrado fuerte"},
     "keys": ["bleed", "blood", "cut", "laceration", "wound", "sangr", "cortad", "herida", "hemorrag"],
     "en": ["Call 911 if the bleeding is heavy or will not stop.",
            "Press firmly on the wound with a clean cloth, gauze, or your hand. Use both hands if you can.",
            "Keep pressing for at least 10 minutes. Do not lift it to check.",
            "If blood soaks through, add more cloth on top and keep pressing. Do not remove the first layer.",
            "If an arm or leg keeps bleeding and you have a tourniquet: place it 2 to 3 inches (5 to 7 cm) above the wound, never on a joint, tighten until the bleeding stops, and write down the time."],
     "es": ["Llame al 911 si sangra mucho o no para.",
            "Presione firmemente la herida con un trapo limpio, gasa o la mano. Use las dos manos si puede.",
            "Siga presionando por lo menos 10 minutos. No la levante para revisar.",
            "Si la sangre traspasa, ponga más tela encima y siga presionando. No quite la primera capa.",
            "Si un brazo o una pierna sigue sangrando y tiene torniquete: póngalo 5 a 7 cm arriba de la herida, nunca sobre una articulación, apriete hasta que pare y anote la hora."]},
    {"id": "infant", "title": {"en": "Infant choking (under 1 year)", "es": "Bebé atragantado (menor de 1 año)"},
     "keys": ["baby", "infant", "newborn", "toddler", "bebe", "bebé", "lactante", "recien nacido"],
     "en": ["Call 911 now, or have someone call while you help.",
            "Lay the baby face down along your forearm, head lower than the chest. Support the head and jaw.",
            "Give 5 firm back blows between the shoulder blades with the heel of your hand.",
            "Turn the baby face up. Give 5 chest thrusts with two fingers in the center of the chest, just below the nipple line.",
            "Repeat 5 back blows and 5 chest thrusts until the object comes out or the baby goes limp. Do not sweep the mouth blindly.",
            "If the baby stops breathing, start infant CPR: 30 gentle compressions with two fingers, then 2 breaths covering the nose and mouth."],
     "es": ["Llame al 911 ahora, o pida que llamen mientras usted ayuda.",
            "Acueste al bebé boca abajo sobre su antebrazo, con la cabeza más baja que el pecho. Sostenga la cabeza y la mandíbula.",
            "Dé 5 golpes firmes entre los omóplatos con la base de la mano.",
            "Voltee al bebé boca arriba. Dé 5 compresiones en el pecho con dos dedos, en el centro, justo debajo de la línea de los pezones.",
            "Repita 5 golpes y 5 compresiones hasta que salga el objeto o el bebé quede flojo. No meta los dedos a ciegas en la boca.",
            "Si el bebé deja de respirar, empiece RCP infantil: 30 compresiones suaves con dos dedos, luego 2 respiraciones cubriendo nariz y boca."]},
    {"id": "choking", "title": {"en": "Choking", "es": "Atragantamiento"},
     "keys": ["chok", "can t breathe food", "something stuck", "atragant", "ahog"],
     "en": ["Ask: are you choking? If they cannot cough, speak or breathe, act now.",
            "Lean them forward. Give 5 firm back blows between the shoulder blades with the heel of your hand.",
            "Give 5 abdominal thrusts: stand behind them, fist above the belly button, pull in and up.",
            "Repeat 5 back blows and 5 thrusts until the object comes out or they can cough or breathe.",
            "If they become unconscious, lower them to the floor, call 911, and start CPR. Look in the mouth before each breath."],
     "es": ["Pregunte: ¿se está ahogando? Si no puede toser, hablar ni respirar, actúe ya.",
            "Inclínelo hacia adelante. Dé 5 golpes firmes entre los omóplatos con la base de la mano.",
            "Dé 5 compresiones abdominales: colóquese detrás, puño arriba del ombligo, empuje hacia adentro y arriba.",
            "Repita 5 golpes y 5 compresiones hasta que salga el objeto o pueda toser o respirar.",
            "Si pierde el conocimiento, bájelo al piso, llame al 911 y empiece RCP. Revise la boca antes de cada respiración."]},
    {"id": "burn", "title": {"en": "Burns", "es": "Quemaduras"},
     "keys": ["burn", "scald", "quemad", "quemo"],
     "en": ["Cool the burn under cool running water for 10 to 20 minutes.",
            "Remove rings, watches and tight clothing near the burn, unless they are stuck to the skin.",
            "Cover loosely with a clean, dry cloth or plastic wrap.",
            "Do not use ice, butter, toothpaste or ointments. Do not pop blisters.",
            "Call 911 for large or deep burns, burns on the face, hands, feet, groin, or burns from chemicals or electricity."],
     "es": ["Enfríe la quemadura con agua fresca corriendo de 10 a 20 minutos.",
            "Quite anillos, relojes y ropa apretada cerca de la quemadura, si no están pegados a la piel.",
            "Cubra sin apretar con un trapo limpio y seco o plástico.",
            "No use hielo, mantequilla, pasta de dientes ni cremas. No reviente las ampollas.",
            "Llame al 911 si la quemadura es grande o profunda, en cara, manos, pies o ingle, o por químicos o electricidad."]},
    {"id": "electric", "title": {"en": "Electric shock", "es": "Descarga eléctrica"},
     "keys": ["electric", "electrocut", "shocked", "live wire", "descarga", "corriente"],
     "en": ["Do not touch the person while they are still in contact with the power.",
            "Turn off the power at the breaker, or unplug it if you can do so safely. If not, move the source away with something dry and non-conductive (wood, rope, plastic).",
            "Call 911.",
            "Once it is safe, check breathing. If they are not breathing, start CPR.",
            "Cool electrical burns with cool water. Get them checked even if they seem fine: heart rhythm problems can start later."],
     "es": ["No toque a la persona mientras siga en contacto con la corriente.",
            "Apague la corriente en el interruptor, o desconecte si es seguro. Si no, aleje la fuente con algo seco que no conduzca (madera, cuerda, plástico).",
            "Llame al 911.",
            "Cuando sea seguro, revise si respira. Si no respira, empiece RCP.",
            "Enfríe las quemaduras con agua fresca. Que lo revisen aunque parezca bien: los problemas del ritmo del corazón pueden empezar después."]},
    {"id": "heat", "title": {"en": "Heat stroke / heat exhaustion", "es": "Golpe de calor"},
     "keys": ["heat", "overheat", "heatstroke", "calor", "insolacion", "sofoc"],
     "en": ["Call 911 if they are confused, pass out, or have hot, dry skin with no sweating. That is heat stroke.",
            "Move them to shade or air conditioning.",
            "Cool them fast: wet their skin and fan them, cold packs on the neck, armpits and groin.",
            "If they are awake and can swallow, give small sips of cool water. Not if they are confused or vomiting.",
            "Stay with them until help arrives."],
     "es": ["Llame al 911 si está confundido, se desmaya, o tiene la piel caliente y seca sin sudar. Es golpe de calor.",
            "Llévelo a la sombra o al aire acondicionado.",
            "Enfríelo rápido: moje la piel y abanique, compresas frías en cuello, axilas e ingle.",
            "Si está despierto y puede tragar, dele sorbos pequeños de agua fresca. No si está confundido o vomita.",
            "Quédese con él hasta que llegue ayuda."]},
    {"id": "cold", "title": {"en": "Hypothermia / frostbite", "es": "Hipotermia / congelación"},
     "keys": ["hypotherm", "frostbit", "freez", "too cold", "shivering", "hipoterm", "congel", "mucho frio", "temblando"],
     "en": ["Call 911 if they are confused, very drowsy, have stopped shivering, or cannot move well.",
            "Get them out of the cold and remove wet clothing. Cover the head and body with dry layers.",
            "Warm the core first: dry blankets, and warm (not hot) drinks if they are awake and can swallow. Skin to skin with another person also works.",
            "Frostbite: rewarm the area in warm water, about 100 to 102 F (37 to 39 C), for 20 to 30 minutes. Do not rub it. Do not use a fire or heater directly on it.",
            "If the area may refreeze, do not thaw it yet. Keep it wrapped and get to help."],
     "es": ["Llame al 911 si está confundido, muy somnoliento, dejó de temblar o no puede mover bien.",
            "Sáquelo del frío y quítele la ropa mojada. Cúbralo con capas secas, incluida la cabeza.",
            "Caliente primero el centro del cuerpo: cobijas secas y bebidas tibias (no calientes) si está despierto y puede tragar. Piel con piel con otra persona también ayuda.",
            "Congelación: caliente la zona en agua tibia, de 37 a 39 °C (100 a 102 °F), de 20 a 30 minutos. No la frote. No use fuego ni calentador directo.",
            "Si la zona puede volver a congelarse, no la descongele todavía. Manténgala envuelta y busque ayuda."]},
    {"id": "allergy", "title": {"en": "Severe allergic reaction", "es": "Reacción alérgica grave"},
     "keys": ["anaphyla", "allergic reaction", "swelling throat", "throat closing", "bee sting", "epipen", "epinephrine",
              "anafilax", "reaccion alergica", "garganta", "picadura", "epinefrina"],
     "en": ["Call 911 now.",
            "Help them use their epinephrine auto-injector in the outer thigh. Press firmly and hold for 3 seconds; clothing is fine.",
            "Sit them up if breathing is hard, or lie them down with legs raised if not. Keep them still.",
            "If there is no improvement in 5 to 15 minutes and a second injector is available, use it.",
            "If they stop breathing, start CPR. Note the time of each injection and tell the paramedics."],
     "es": ["Llame al 911 ahora.",
            "Ayúdele a usar su autoinyector de epinefrina en la parte de afuera del muslo. Presione firme 3 segundos; la ropa no importa.",
            "Siéntelo si le cuesta respirar, o acuéstelo con las piernas levantadas si no. Manténgalo quieto.",
            "Si no mejora en 5 a 15 minutos y tiene un segundo inyector, úselo.",
            "Si deja de respirar, empiece RCP. Anote la hora de cada inyección y dígasela a los paramédicos."]},
    {"id": "stroke", "title": {"en": "Stroke (FAST)", "es": "Derrame cerebral"},
     "keys": ["stroke", "face droop", "slurred", "one side", "derrame", "embolia", "cara caida", "habla rara"],
     "en": ["Think FAST: Face drooping, Arm weakness, Speech trouble, Time to call 911.",
            "Call 911 right away. Note the time the first symptom started.",
            "Keep them comfortable, with the head slightly raised. Nothing to eat or drink.",
            "Do not give aspirin or other medicine unless a medical professional tells you to.",
            "If they vomit, roll them onto their side. If they stop breathing, start CPR."],
     "es": ["Revise: cara caída, debilidad en un brazo, habla rara. Llame al 911 ya.",
            "Llame al 911 de inmediato. Anote la hora en que empezó el primer síntoma.",
            "Manténgalo cómodo, con la cabeza un poco levantada. Nada de comer ni beber.",
            "No le dé aspirina ni otro medicamento salvo que un profesional de salud se lo indique.",
            "Si vomita, póngalo de lado. Si deja de respirar, empiece RCP."]},
    {"id": "heart", "title": {"en": "Heart attack signs", "es": "Señales de infarto"},
     "keys": ["heart attack", "chest pain", "chest pressure", "infarto", "dolor de pecho", "dolor en el pecho", "ataque al corazon"],
     "en": ["Call 911 now. Do not let them drive themselves.",
            "Have them sit or lie down and stay still. Loosen tight clothing.",
            "If they are not allergic to aspirin, have no bleeding problem, and no doctor has told them to avoid it: have them chew one regular 325 mg aspirin, or four low-dose 81 mg tablets.",
            "If they collapse and stop breathing, start CPR and get an AED."],
     "es": ["Llame al 911 ahora. No deje que maneje.",
            "Que se siente o se acueste y no se mueva. Afloje la ropa apretada.",
            "Si no es alérgico a la aspirina, no tiene problema de sangrado y ningún médico se lo prohibió: que mastique una aspirina regular de 325 mg, o cuatro de dosis baja de 81 mg.",
            "Si se desmaya y no respira, empiece RCP y busque un DEA."]},
    {"id": "seizure", "title": {"en": "Seizure", "es": "Convulsión"},
     "keys": ["seizure", "convuls", "shaking uncontrollably", "ataque epilep", "epilep"],
     "en": ["Move hard or sharp objects away. Cushion the head with something soft.",
            "Do not hold them down and do not put anything in the mouth.",
            "Time the seizure.",
            "When it stops, roll them onto their side and check breathing.",
            "Call 911 if it lasts over 5 minutes, another follows, they are hurt, it is their first, they are pregnant, or they do not wake up."],
     "es": ["Quite objetos duros o filosos. Proteja la cabeza con algo blando.",
            "No lo sujete y no le meta nada en la boca.",
            "Mida cuánto dura.",
            "Cuando pare, póngalo de lado y revise la respiración.",
            "Llame al 911 si dura más de 5 minutos, viene otra convulsión, se lastimó, es la primera vez, está embarazada o no despierta."]},
    {"id": "fracture", "title": {"en": "Broken bone / fall", "es": "Fractura / caída"},
     "keys": ["broke", "fractur", "bone", "fell", "fall", "ladder", "sprain", "hueso", "se cayo", "caida", "escalera", "roto", "quebr"],
     "en": ["If they fell from height or hurt the neck or back, do not move them. Call 911.",
            "Keep the injured part still, as you found it. Support it above and below the break.",
            "If it is bleeding, control the bleeding first with pressure.",
            "Wrap a cold pack in cloth and apply it for 20 minutes at a time.",
            "Call 911 if bone shows, the limb looks bent or twisted, or it is numb, pale or cold below the injury."],
     "es": ["Si cayó de altura o se lastimó cuello o espalda, no lo mueva. Llame al 911.",
            "Mantenga quieta la parte lastimada como la encontró. Sosténgala arriba y abajo de la fractura.",
            "Si sangra, controle primero el sangrado con presión.",
            "Envuelva una compresa fría en tela y aplíquela 20 minutos a la vez.",
            "Llame al 911 si se ve el hueso, el miembro está chueco o torcido, o está dormido, pálido o frío debajo de la lesión."]},
    {"id": "chemical", "title": {"en": "Chemical / ammonia / refrigerant / chlorine exposure", "es": "Químicos / amoníaco / refrigerante / cloro"},
     "keys": ["chemical", "chlorine", "gas", "breathed", "inhaled", "ammonia", "refrigerant", "gas leak", "fumes", "in the eye", "eyes", "quimico", "cloro", "amoniaco", "refrigerante", "fuga de gas", "ojos", "vapores"],
     "en": ["Get everyone to fresh air first. Do not enter a gas cloud without proper protection.",
            "Call 911 and say what the chemical is, if you know it. Never mix bleach with ammonia or acids: it makes toxic gas.",
            "Skin or eyes: flush with lots of clean, lukewarm water for at least 15 minutes. Remove contaminated clothing.",
            "Trouble breathing, coughing or wheezing: keep them sitting up in fresh air.",
            "If they are not breathing, start CPR."],
     "es": ["Primero lleve a todos al aire libre. No entre a una nube de gas sin protección adecuada.",
            "Llame al 911 y diga qué es el químico, si lo sabe. Nunca mezcle cloro con amoníaco ni con ácidos: produce gas tóxico.",
            "Piel u ojos: enjuague con mucha agua limpia y tibia por lo menos 15 minutos. Quite la ropa contaminada.",
            "Si le cuesta respirar, tose o silba al respirar: manténgalo sentado al aire libre.",
            "Si no respira, empiece RCP."]},
    {"id": "head", "title": {"en": "Head injury", "es": "Lesión de cabeza"},
     "keys": ["head", "concussion", "skull", "hit his head", "hit her head", "hit your head", "cabeza", "craneo", "conmocion"],
     "en": ["Call 911 if they lost consciousness, are confused or drowsy, vomit repeatedly, have a seizure, weakness, unequal pupils, or clear fluid from the ears or nose.",
            "Keep them still and lying down. Do not let them walk, drive, or be left alone.",
            "If they vomit, roll them onto their side, keeping the head and neck in line.",
            "Watch breathing and how awake they are. If they stop breathing, start CPR.",
            "No food or drink. Recheck them every 15 minutes and tell 911 if they get worse."],
     "es": ["Llame al 911 si perdió el conocimiento, está confundido o somnoliento, vomita varias veces, tiene convulsión, debilidad, pupilas desiguales, o líquido claro por oídos o nariz.",
            "Manténgalo quieto y acostado. No deje que camine, maneje ni se quede solo.",
            "Si vomita, póngalo de lado, con la cabeza y el cuello alineados.",
            "Vigile la respiración y qué tan despierto está. Si deja de respirar, empiece RCP.",
            "Nada de comer ni beber. Revise cada 15 minutos y llame al 911 si empeora."]},
    {"id": "shock", "title": {"en": "Shock", "es": "Choque (shock)"},
     "keys": ["shock", "pale", "clammy", "faint", "dizzy", "palido", "sudor frio", "mareado", "desmay"],
     "en": ["Call 911.",
            "Have them lie down. If there is no head, neck, back or leg injury, raise the legs a little.",
            "Keep them warm with a blanket. Do not let them walk or stand up.",
            "Nothing to eat or drink.",
            "Watch their breathing. If they vomit, roll them onto their side. If they stop breathing, start CPR."],
     "es": ["Llame al 911.",
            "Acuéstelo. Si no tiene lesión de cabeza, cuello, espalda o piernas, levante un poco las piernas.",
            "Manténgalo abrigado con una cobija. No deje que camine ni se levante.",
            "Nada de comer ni beber.",
            "Vigile su respiración. Si vomita, póngalo de lado. Si deja de respirar, empiece RCP."]},
    {"id": "unconscious", "title": {"en": "Unconscious but breathing", "es": "Inconsciente pero respira"},
     "keys": ["passed out breathing", "unconscious breathing", "recovery position", "desmayado respira", "posicion de recuperacion"],
     "en": ["Call 911.",
            "If there is no neck or back injury, roll them onto their side, top knee bent, and tilt the head back slightly to keep the airway open.",
            "Check breathing every minute. If it stops, start CPR.",
            "If they wake up, keep them lying down and do not give them food or drink until help has checked them."],
     "es": ["Llame al 911.",
            "Si no hay lesión de cuello o espalda, póngalo de lado con la rodilla de arriba doblada e incline la cabeza un poco hacia atrás para que respire bien.",
            "Revise la respiración cada minuto. Si deja de respirar, empiece RCP.",
            "Si despierta, manténgalo acostado y no le dé comida ni bebida hasta que lo revise un profesional."]},
    {"id": "co", "title": {"en": "Carbon monoxide (CO) poisoning", "es": "Intoxicación por monóxido de carbono"},
     "keys": ["carbon monoxide", "monoxide", "co alarm", "generator", "monoxido", "generador", "alarma de co"],
     "en": ["Get everyone out of the building into fresh air now.",
            "Call 911 from outside.",
            "Never run a generator, grill, camp stove or gas heater indoors or in a garage, even with windows open.",
            "Watch for headache, dizziness, nausea, confusion and weakness. Several people sick at once is a warning sign.",
            "If they are not breathing normally, start CPR. Keep the person in fresh air until help arrives."],
     "es": ["Saque a todos del edificio al aire libre ahora mismo.",
            "Llame al 911 desde afuera.",
            "Nunca use generadores, parrillas, estufas de campamento ni calentadores de gas dentro de casa o en el garaje, aunque tenga ventanas abiertas.",
            "Revise dolor de cabeza, mareo, náusea, confusión y debilidad. Si varias personas se enferman a la vez, es señal de alarma.",
            "Si no respira normal, empiece RCP. Mantenga a la persona al aire libre hasta que llegue ayuda."]},
    {"id": "poison", "title": {"en": "Swallowed poison or medicine", "es": "Veneno o medicina tragada"},
     "keys": ["poison", "swallow", "overdose", "ingested", "pills", "bleach", "veneno", "trago", "tragó", "sobredosis", "envenen", "pastillas", "lejia", "lejía"],
     "en": ["Call Poison Help: 1-800-222-1222 (US). Call 911 instead if they are unconscious, having a seizure, or not breathing normally.",
            "Do not make them vomit unless a poison expert tells you to.",
            "Keep the container or label, so you can say exactly what was taken and how much.",
            "If they are awake, give nothing by mouth unless the poison expert says so. Do not give anything if they are drowsy or confused.",
            "If they are not breathing, start CPR."],
     "es": ["Llame a la línea de control de envenenamientos: 1-800-222-1222 (EE. UU.). Llame al 911 si está inconsciente, con convulsiones o no respira normal.",
            "No le provoque vómito a menos que un experto en venenos se lo indique.",
            "Guarde el envase o la etiqueta para decir exactamente qué tomó y cuánto.",
            "Si está despierto, no le dé nada por boca salvo que el experto lo diga. No le dé nada si está somnoliento o confundido.",
            "Si no respira, empiece RCP."]},
    {"id": "snake", "title": {"en": "Snake bite", "es": "Mordedura de serpiente"},
     "keys": ["snake", "rattlesnake", "venomous", "serpiente", "vibora", "cascabel"],
     "en": ["Call 911 or get to a hospital now. Keep the person calm and still.",
            "Keep the bitten limb still and about level with the heart. Remove rings and tight clothing before swelling starts.",
            "Do not cut the wound, do not suck out venom, do not use a tourniquet, and do not put ice on it.",
            "Mark the edge of the swelling with a pen and note the time. If it is safe, note what the snake looked like.",
            "If they stop breathing, start CPR."],
     "es": ["Llame al 911 o vaya al hospital ahora. Mantenga a la persona tranquila y quieta.",
            "Mantenga la extremidad mordida quieta y a la altura del corazón. Quite anillos y ropa apretada antes de que se hinche.",
            "No corte la herida, no chupe el veneno, no ponga torniquete ni hielo.",
            "Marque con lápiz el borde de la hinchazón y anote la hora. Si es seguro, anote cómo era la serpiente.",
            "Si deja de respirar, empiece RCP."]},
    {"id": "dehydrate", "title": {"en": "Dehydration: vomiting or diarrhea", "es": "Deshidratación: vómito o diarrea"},
     "keys": ["dehydrat", "vomit", "diarrhea", "diarrhoea", "throwing up", "deshidrat", "diarrea"],
     "en": ["Call 911 if they are confused, cannot keep any fluid down, have not urinated in 8 hours, or are very drowsy.",
            "Give small, frequent sips of clean water, or oral rehydration solution: 1 liter of clean water, 6 level teaspoons of sugar, and half a level teaspoon of salt.",
            "Give a few sips every 5 to 10 minutes. If they vomit, wait a few minutes and start again slowly.",
            "Keep them resting in shade or a cool place.",
            "Wash hands carefully, boil or treat drinking water, and keep food and cups separate to stop it spreading."],
     "es": ["Llame al 911 si está confundido, no retiene ningún líquido, no ha orinado en 8 horas o está muy somnoliento.",
            "Dé sorbos pequeños y frecuentes de agua limpia o suero oral: 1 litro de agua limpia, 6 cucharaditas rasas de azúcar y media cucharadita rasa de sal.",
            "Dé unos sorbos cada 5 a 10 minutos. Si vomita, espere unos minutos y empiece otra vez despacio.",
            "Manténgalo descansando a la sombra o en un lugar fresco.",
            "Lávese bien las manos, hierva o trate el agua, y separe la comida y los vasos para no contagiar a otros."]},
]

# Used when no card matches. Never a random article: this is the thing that always helps.
GENERAL_CARD = {"id": "general", "title": {"en": "Unclear emergency", "es": "Emergencia no clara"},
                "keys": [],
                "en": ["Call 911 now.",
                       "Stay with the person and keep them calm.",
                       "Check: are they awake, and are they breathing? If not breathing, start CPR.",
                       "Say what happened, or type it, and I will show the closest first-aid card."],
                "es": ["Llame al 911 ahora.",
                       "Quédese con la persona y manténgala tranquila.",
                       "Revise: ¿está despierta y respira? Si no respira, empiece RCP.",
                       "Diga qué pasó, o escríbalo, y le mostraré la tarjeta de primeros auxilios más cercana."]}

# Card ids a first-aid instructor or clinician has checked and signed off. Empty until that happens:
# every card below is a draft. Add an id here only after a qualified review, and note who reviewed it.
REVIEWED_BY_CLINICIAN = set()


ASK_PREFIXES = ["ask them", "ask him", "ask her", "ask", "tell them", "tell him", "tell her", "say",
                "how do i say", "how do you say", "in spanish", "in english",
                "preguntele", "pregunta", "digale", "diga", "como se dice", "en ingles", "en espanol"]


def _hits(text_norm, keys):
    words = text_norm.split()
    score = 0
    for k in keys:
        kn = norm(k)
        if not kn:
            continue
        if " " in kn:
            score += 2 if kn in text_norm else 0
        elif any(w.startswith(kn) for w in words):
            score += 1
    return score


# A baby or infant with a breathing or choking word goes to the infant card, never the adult CPR or
# choking card (adult compression depth and back-blow force are wrong for a baby).
INFANT_TRIGGER = ["chok", "breath", "respir", "ahog", "atragant", "asfix"]


def match_card(text):
    t = norm(text)
    infant = next(c for c in FIRST_AID if c["id"] == "infant")
    if _hits(t, infant["keys"]) and any(w in t for w in INFANT_TRIGGER):
        return infant
    best, best_score = None, 0
    for card in FIRST_AID:
        s = _hits(t, card["keys"])
        if s > best_score:
            best, best_score = card, s
    return best


def is_phrase_request(text):
    t = norm(text)
    return any(t.startswith(p) or (" " + p + " ") in (" " + t + " ") for p in ASK_PREFIXES)


def match_phrase(text):
    t = norm(text)
    best, best_score = None, 0
    for ph in PHRASES:
        s = _hits(t, ph["keys"])
        if s > best_score:
            best, best_score = ph, s
    return best
