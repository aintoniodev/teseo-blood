//! Saca de Teseo las cuentas privadas del ajuste del despertar (`sys::threads`) y de las pausas (`pauses.rs`) y les
//! pone una puerta. El código es el de la fuente; solo se le añaden funciones que lo llaman.
use std::{env, fs, path::Path};

/// El texto entre `from` (incluido) y la primera aparición de `to` después (excluida).
fn between<'a>(text: &'a str, from: &str, to: &str) -> &'a str {
    let a = text.find(from).unwrap_or_else(|| panic!("falta {from}"));
    let b = text[a..].find(to).unwrap_or_else(|| panic!("falta {to}"));
    &text[a..a + b]
}

fn replaced(text: &str, from: &str, to: &str) -> String {
    assert!(text.contains(from), "falta {from}");
    text.replace(from, to)
}

pub fn main(src: &str) {
    let out = env::var("OUT_DIR").unwrap();
    println!("cargo::rerun-if-changed={src}/sys.rs");
    println!("cargo::rerun-if-changed={src}/pauses.rs");
    let sys = fs::read_to_string(format!("{src}/sys.rs")).unwrap();
    let opening = "pub(crate) mod threads {\n";
    let threads = &between(&sys, opening, "\n}\n")[opening.len()..];

    let marker = "if let Some(ns) = measure_wake(dwell, 7, CALIBRATION_LIMIT) {";
    let calibration = &between(threads, marker, "\n        }\n    }")[marker.len()..];
    let over = between(threads, "let from = if rousable {", "rounds += 1;");
    let median = between(threads, "samples.sort_unstable();", "\n    }");
    // `spin_budget` lee el reloj: aquí se compone igual con el instante dado.
    let budget = between(threads, "pub(crate) fn spin_budget()", "fn budget_for");
    assert!(budget.contains("if congested(nanos_since(base())) {\n            Duration::ZERO\n        } else {\n            budget_for(wake_cost())"));

    let probe = format!(
        r#"
pub mod probe {{
    use super::*;

    fn apply_calibration(ns: u64) {{{calibration}
    }}

    fn keeps_spinning(start: u64, now: u64, budget: u64, rousable: bool) -> bool {{
        {over}
        true
    }}

    pub fn median(mut samples: Vec<u64>) -> Option<u64> {{
        {median}
    }}

    pub fn budget_ns(cost: u64) -> u128 {{
        budget_for(Duration::from_nanos(cost)).as_nanos()
    }}

    pub fn reset() {{
        unfreeze_for_tests();
        for counter in [&WAKE_COST_NS, &MEASURED_NS, &ROUSED_NS, &PREEMPTIONS, &LAST_PREEMPTION_NS, &CONGESTED_UNTIL_NS] {{
            counter.store(0, Ordering::Relaxed);
        }}
        for slot in &RECENT_NS {{
            slot.store(0, Ordering::Relaxed);
        }}
        RECENT_AT.store(0, Ordering::Relaxed);
    }}

    /// Fija el coste y lo congela, como hacen las pruebas (para medir el giro).
    pub fn force(ns: u64) {{
        set_wake_cost_for_tests(ns);
    }}

    pub fn thaw() {{
        unfreeze_for_tests();
    }}

    pub fn learn(ns: u64) -> u128 {{
        learn_wake(ns);
        wake_cost().as_nanos()
    }}

    pub fn calibrate(ns: u64) -> (u128, u64) {{
        apply_calibration(ns);
        (wake_cost().as_nanos(), measured_wake_us())
    }}

    pub fn preempt(now: u64) -> bool {{
        note_preemption(now);
        congested(now)
    }}

    pub fn budget_at(now: u64) -> (u128, bool) {{
        let budget = if congested(now) {{ Duration::ZERO }} else {{ budget_for(wake_cost()) }};
        (budget.as_nanos(), congested(now))
    }}

    pub fn rouse_at(now: u64) {{
        ROUSED_NS.store(now, Ordering::Relaxed);
    }}

    pub fn over(start: u64, now: u64, budget: u64, rousable: bool) -> bool {{
        !keeps_spinning(start, now, budget, rousable)
    }}
}}
"#
    );
    // El congelado del coste es solo de pruebas: aquí hace falta para medir el giro, así que se quita su `cfg`.
    let mut threads = threads.to_string();
    for item in [
        "        if FROZEN.load(Ordering::Relaxed) {",
        "    static FROZEN: AtomicBool",
        "    pub(crate) fn set_wake_cost_for_tests",
        "    pub(crate) fn unfreeze_for_tests",
    ] {
        let at = threads.find(item).unwrap_or_else(|| panic!("falta {item}"));
        let cfg = threads[..at].rfind("#[cfg(test)]").unwrap();
        threads.replace_range(cfg..cfg + "#[cfg(test)]".len(), "");
    }
    fs::write(Path::new(&out).join("threads_probe.rs"), format!("{threads}\n{probe}")).unwrap();

    let pauses = fs::read_to_string(format!("{src}/pauses.rs")).unwrap();
    let golden = between(&pauses, "const GOLDEN: u64", "\n");
    let one_in = between(&pauses, "const PANIC_ONE_IN: u64", "\n");
    let mix = between(&pauses, "fn mix(state: u64) -> u64 {", "\n    /// El siguiente");
    // Lo que hace cada número, devuelto en vez de hecho.
    let action = between(&pauses, "let amount = random >> 8;", "\n    }\n}");
    let action = replaced(action, "0..=3 => {}", "0..=3 => (0, 0),");
    let spin = between(&action, "for _ in 0..amount % 2_000 {", "\n            }\n").to_string();
    assert!(spin.contains("std::hint::spin_loop();"));
    let action = replaced(&action, &format!("{spin}\n            }}\n"), "(1, amount % 2_000)\n            }\n");
    let action = replaced(&action, "6 => std::thread::yield_now(),", "6 => (2, 0),");
    let action = replaced(
        &action,
        "_ => std::thread::sleep(Duration::from_micros(1 + amount % 50)),",
        "_ => (3, 1 + amount % 50),",
    );
    // La semilla de cada hilo y el paso, tal como están en `number`; y el dado de los pánicos.
    for line in [
        "mix(seed ^ mix(thread.wrapping_add(GOLDEN)))",
        "let next = now.wrapping_add(GOLDEN);",
        "let random = mix(seed ^ mix(crossing.wrapping_add(GOLDEN)));",
        "random.is_multiple_of(PANIC_ONE_IN)",
    ] {
        assert!(pauses.contains(line), "falta {line}");
    }
    let probe = format!(
        r#"{golden}
{one_in}
{mix}

#[allow(unreachable_code, unused_parens)]
pub fn action(random: u64) -> (u64, u64) {{
    {action}
}}

pub fn thread_state(seed: u64, thread: u64) -> u64 {{
    mix(seed ^ mix(thread.wrapping_add(GOLDEN)))
}}

pub fn step(now: u64) -> (u64, u64) {{
    let next = now.wrapping_add(GOLDEN);
    (next, mix(next))
}}

pub fn panics(seed: u64, crossing: u64) -> bool {{
    let random = mix(seed ^ mix(crossing.wrapping_add(GOLDEN)));
    random.is_multiple_of(PANIC_ONE_IN)
}}
"#
    );
    fs::write(Path::new(&out).join("pauses_probe.rs"), probe).unwrap();
}
