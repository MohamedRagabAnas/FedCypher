MATCH (person:Person)-[:HAS_CONDITION]->(condition:MedicalCondition)
RETURN person.firstName AS person, condition.name AS condition, condition.diagnosedYear AS diagnosed_year
ORDER BY person
