MATCH (person:Person)-[:TAKES_MEDICATION]->(medication:Medication)
RETURN person.firstName AS person, medication.name AS medication, medication.dose AS dose, medication.frequency AS frequency
ORDER BY person
