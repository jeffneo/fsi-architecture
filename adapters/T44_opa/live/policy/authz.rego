# Case-scope policy for the investigation API (T44). The API asks for data.cf.authz.decision with
# input {subject: {id, groups, scopes}, case, purpose} and applies allowedIds in every Cypher template.
package cf.authz

import rego.v1

members := object.get(data.cfdata.cases, object.get(input, "case", ""), {"members": []}).members

subject_scopes := object.get(object.get(input, "subject", {}), "scopes", [])

subject_groups := object.get(object.get(input, "subject", {}), "groups", [])

missing contains "subject" if not input.subject.id

missing contains "case" if not input["case"]

missing contains "purpose" if not input.purpose

missing contains "purpose" if {
	input.purpose
	not data.cfdata.purposes[input.purpose]
}

# A deny rule removes a scope from members of a group, whatever scopes they hold.
denied_scope contains [r.scope, r.rule] if {
	some r in data.cfdata.deny
	r.group in subject_groups
}

visible(m) if m.scope == null

visible(m) if {
	m.scope != null
	m.scope in subject_scopes
	not denied(m.scope)
}

denied(s) if {
	some d in denied_scope
	d[0] == s
}

# Intermediaries: a member reached through another member is visible only if that member is (three levels).
level1 contains m.id if {
	some m in members
	m.via == null
	visible(m)
}

level2 contains m.id if {
	some m in members
	m.via in level1
	visible(m)
}

level3 contains m.id if {
	some m in members
	m.via in level2
	visible(m)
}

allowed := (level1 | level2) | level3

reasons contains sprintf("denied: %s", [d[1]]) if {
	some d in denied_scope
	some m in members
	m.scope == d[0]
}

decision := {"allow": false, "allowedIds": [], "count": 0, "reasons": sort([sprintf("missing context: %s", [x]) | some x in missing])} if count(missing) > 0

decision := {"allow": count(allowed) > 0, "allowedIds": sort(allowed), "count": count(allowed), "reasons": sort(reasons)} if count(missing) == 0
