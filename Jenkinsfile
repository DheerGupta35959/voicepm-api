pipeline {
    agent any

    options {
        buildDiscarder logRotator(artifactDaysToKeepStr: '', artifactNumToKeepStr: '', daysToKeepStr: '', numToKeepStr: '10')
        disableConcurrentBuilds()
    }

    stages{

        stage('Checkout SCM'){
            steps{
                checkout scm
            }
        }

        stage('Building Code For Master Branch'){
            when{
                branch "main"
                beforeAgent true
            }

            agent {
                label 'docker_agent_7'
            }

            stages{
                stage('Building Image For Master Branch'){
                    steps{
                        sh 'docker build . -t registry.toshalinfotech.com/voicepm/api/prod:0.$BUILD_NUMBER --file Dockerfile'
                    }
                }

                stage('push to registry'){
                    steps{
                        sh 'docker push registry.toshalinfotech.com/voicepm/api/prod:0.$BUILD_NUMBER'
                    }
                }

                stage('deploy docker image to Production'){
                    steps{
                        sh 'echo voicepm_image=registry.toshalinfotech.com/voicepm/api/prod:0.$BUILD_NUMBER > .env'
                        sh 'echo publish_env=prod >> .env'
                        sh 'docker compose --env-file .env down'
                        sh 'docker compose --env-file .env up -d'
                    }
                }
            }
        }
    }
    
    post {
        always {
            cleanWs()
            
            emailext(
                body: '''${SCRIPT, template="groovyyy-html.template"}''',
                mimeType: 'text/html',
                to: "itw.dheerg@gmail.com",
                subject: """[Jenkins] ${env.JOB_BASE_NAME} ${currentBuild.result == 'SUCCESS' ? 'Build Success ✅' : currentBuild.result == 'FAILURE' ? 'Build Failure ❌' : currentBuild.result == 'ABORTED' ? 'Build Aborted ⏸️' : currentBuild.result == 'UNSTABLE' ? 'Build Unstable ⚠️' : '🔍 Build Status Unknown'}""",
                attachLog: true
            )
        }
    }
}