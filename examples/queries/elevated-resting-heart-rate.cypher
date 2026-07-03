MATCH (person:Person)-[:HAS_OBSERVATION]->(observation:HealthObservation)
WHERE observation.observationType = 'resting-heart-rate' AND observation.value > 80
RETURN person.firstName AS person, observation.value AS heart_rate, observation.unit AS unit
ORDER BY heart_rate
