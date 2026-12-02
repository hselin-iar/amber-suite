# Generic Clause Splitting Examples (Synthetic Non-Hero Patterns)

Example 1 (multi-condition sentence -> two atomic spans):
Input: "Provide X kW continuous output at 0.8 PF and max Y % transient dip."
-> Span A: "Provide X kW continuous output at 0.8 PF" (parameter=rated_output_power, condition={power_factor: 0.8})
-> Span B: "max Y % transient dip" (parameter=voltage_dip_transient, operator=le)

Example 2 (assertion-only supplier prose):
Input: "Equipment complies with all requirements of Section Z."
-> Do NOT synthesize a numeric claim; set `is_assertion_only=true`.
