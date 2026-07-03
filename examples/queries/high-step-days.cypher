MATCH (person:Person)-[:HAS_ACTIVITY]->(activity:DailyActivity)
WHERE activity.steps >= 10000
RETURN person.firstName AS person, activity.date AS date, activity.steps AS steps
ORDER BY steps
