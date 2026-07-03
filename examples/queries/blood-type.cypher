MATCH (person:Person)
WHERE person.bloodType = 'O-'
RETURN person.firstName AS person, person.bloodType AS blood_type
ORDER BY person
